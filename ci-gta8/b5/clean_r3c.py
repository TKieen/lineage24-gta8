# SPDX-License-Identifier: Apache-2.0
"""Assemble a full non-A/B OTA using only the two pinned, public packages."""
import hashlib
import os
from pathlib import Path
import struct
import subprocess
import zipfile

import brotli

from check_volumes import CERT, UPDATER, download_artifact, sign
from clean_r3b import BOOT_SHA, META, SCRIPT, SIZES, deterministic_ranges
from product_report import BASE_PRODUCT, BASE_VBMETA, BLOCK, SIZE, unfold
from recovery_inputs import ci_dir, digest, require
from webview_r3c import APK_HASH

NAME = 'lineage-24.0-UNOFFICIAL-gta8-r3c-clean'
PRODUCT = 'ed990175bcbdcacc89b48433457138569f53a55a445ddd7d74726b0e1ba4f42e'
VBMETA = 'f74646e46335373c3ba455838f2052d4ea9bd2004d11770208510172d49cdfb1'
VERIFY = 'check-installed.sh'


def sha(data):
    return hashlib.sha256(data).hexdigest()


def patch_product(ota):
    """Apply the public WebView delta to a verified image on the runner."""
    lines = ota.read('product.transfer.list').decode('ascii').splitlines()
    require(lines[:4] == ['4', '68714', '0', '0'] and len(lines) == 85, 'Delta header')
    raw = memoryview(brotli.decompress(ota.read('product.new.dat.br')))
    require(len(raw) == 68714 * BLOCK and not ota.read('product.patch.dat'), 'Delta data')
    pos = last = 0
    image = Path('product.img')
    with image.open('r+b') as stream:
        for line in lines[4:]:
            op, a, b = line.split(',')
            start, end = int(a), int(b)
            require(op == 'new 2' and last <= start < end <= SIZE // BLOCK, 'Delta range')
            size = (end - start) * BLOCK
            stream.seek(start * BLOCK)
            require(stream.write(raw[pos:pos+size]) == size, 'Short delta write')
            pos += size
            last = end
    require(pos == len(raw) and digest(image) == PRODUCT, 'Patched image mismatch')
    subprocess.run(['e2fsck', '-fn', image], check=True)
    subprocess.run(['debugfs', '-R', 'dump /app/webview/webview.apk webview.apk', image], check=True)
    require(digest(Path('webview.apk')) == APK_HASH, 'WebView provider changed')
    print('Verified release product and unmodified dual-ABI provider', flush=True)


def full_product():
    blocks = SIZE // BLOCK
    commands = ['4', str(blocks), '0', '0']
    encoder = brotli.Compressor(quality=4)
    chunks = []
    with Path('product.img').open('rb') as stream:
        for start in range(0, blocks, 1024):
            stop = min(start + 1024, blocks)
            data = stream.read((stop - start) * BLOCK)
            require(len(data) == (stop - start) * BLOCK, 'Truncated product')
            commands.append(f'new 2,{start},{stop}')
            chunks.append(encoder.process(data))
        require(not stream.read(1), 'Oversized product')
    chunks.append(encoder.finish())
    payload = b''.join(chunks)
    decoder = brotli.Decompressor()
    check = hashlib.sha256()
    for pos in range(0, len(payload), 65536):
        check.update(decoder.process(payload[pos:pos+65536]))
    require(decoder.is_finished() and check.hexdigest() == PRODUCT, 'Brotli round-trip')
    return ('\n'.join(commands) + '\n').encode('ascii'), payload


def main():
    root = ci_dir()
    root.mkdir(mode=0o700)
    os.chdir(root)
    download_artifact(18229967322, 52724101194, 1575368235,
                      '1445febcd7663c796a2660f1d76cd6613f12dd426e6eb9d3d594349534fd70e6',
                      Path('r3.zip'))
    download_artifact(18231818765, 52730879497, 151793196,
                      '52b713fd8c6cd5b2c4089065cd7326f7346d4e4e20a99ffe0595238542f3d20f',
                      Path('delta.zip'))
    os.environ.pop('GH_TOKEN', None)
    unfold('product')
    with zipfile.ZipFile('delta.zip') as delta, zipfile.ZipFile('r3.zip') as base:
        cert = base.read(CERT)
        require(cert == delta.read(CERT) and base.read(UPDATER) == delta.read(UPDATER),
                'Package identity mismatch')
        patch_product(delta)
        files = {n: base.read(n) for n in base.namelist()
                 if n not in (CERT, 'product.new.dat.br', 'product.transfer.list', 'vbmeta.img')}
        files['vbmeta.img'] = delta.read('vbmeta.img')
    require(sha(files['boot.img']) == BOOT_SHA and sha(files['recovery.img']) ==
            'cf04f023add70546e373e1f82c6843310101fc67f447dd088fdf391a0a01e407', 'Boot or RC2')
    vb = files['vbmeta.img']
    require(len(vb) == 12288 and sha(vb) == VBMETA and vb[:4] == b'AVB0'
            and vb[120:124] == bytes(4), 'Unexpected verified boot metadata')
    require(sha(files[SCRIPT]) == 'f14e8285ba148d140d690cc770ca78a6b70fab74ba79a3dde420d4384f1e0b5b'
            and sha(files[VERIFY]) == '56a30d99579fdc949aa461c72effa61e32b871e7dff47d227b7cd1ca57e136b9',
            'Installer changed')
    files[SCRIPT] = files[SCRIPT].replace(b'r3b', b'r3c')
    check = files[VERIFY].decode('ascii').replace('r3b', 'r3c')
    check = check.replace(BASE_PRODUCT, PRODUCT).replace(BASE_VBMETA, VBMETA)
    require(check.count(PRODUCT) == check.count(VBMETA) == 1, 'Missing readback check')
    files[VERIFY] = check.encode('ascii')
    subprocess.run(['sh', '-n'], input=files[VERIFY], check=True)
    files['product.transfer.list'], files['product.new.dat.br'] = full_product()
    for part, size in SIZES.items():
        table = files[part + '.transfer.list']
        require(deterministic_ranges(table, size) == table, 'Invalid image coverage')
    sign(files, cert, NAME)
    ota = Path(NAME + '-SM-X205-DXJ5.zip')
    with zipfile.ZipFile(ota) as archive, ota.open('rb') as stream:
        for name, offset, size in ((META, 69, 335), (META+'.pb', 472, 214)):
            entry = archive.getinfo(name)
            stream.seek(entry.header_offset + 26)
            n, extra = struct.unpack('<HH', stream.read(4))
            require(entry.header_offset + 30 + n + extra == offset
                    and entry.file_size == size and entry.compress_type == 0, 'Metadata offset')
        for part in SIZES:
            for ext in ('.new.dat.br', '.patch.dat'):
                require(archive.getinfo(part + ext).compress_type == 0, 'Must be stored')
    print('Verified clean r3c', ota.stat().st_size, digest(ota))


if __name__ == '__main__':
    main()
