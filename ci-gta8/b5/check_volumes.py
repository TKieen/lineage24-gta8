# SPDX-License-Identifier: Apache-2.0
"""Package a pinned DXJ5 diagnostic or the separate r3 block restoration on Actions."""
import hashlib
import os
from pathlib import Path
import struct
import subprocess
import sys
import urllib.request
import zipfile

from recovery_inputs import api, ci_dir, digest, metadata, require, retry

HERE = Path(__file__).resolve().parent
ARTIFACT = 18218841835
R3 = 'd3f4a9d0281e4f70722f0b9689bd43b937e0766317b683e39486f31ed30da48e'
LENGTH = 1575416841
UPDATER = 'META-INF/com/google/android/update-binary'
CERT = 'META-INF/com/android/otacert'
KEY_URL = ('https://raw.githubusercontent.com/LineageOS/android_build/'
           '90d006387398ae6899145e6531a304500cfa0f70/target/product/security/testkey.pk8')
# Ubuntu jammy archive checksums, no system package installation.
DEBS = {
    'a/android-platform-build/signapk_10.0.0+r36-1_all.deb':
        '90cdc47dc837871c414294568e11d04557a31e8c6ab943e81e7814efabd0b74f',
    'a/android-platform-tools-apksig/libapksig-java_31.0.2-1_all.deb':
        'a9a5642874f6330c1d62a9240852b23181d0bd1c47c79c8a014530ec12460d61',
    'b/bouncycastle/libbcprov-java_1.68-5_all.deb':
        '42f9d541d060c932f52baa0915c72b6573f216a2795733db9e3e8b0d597822cf',
    'b/bouncycastle/libbcpkix-java_1.68-5_all.deb':
        '59927d226f0d906347f8f6c0e60046acb281cfe7cc3250afe7d7313c92ca1ef6',
}


def fetch(url):
    def read():
        with urllib.request.urlopen(url, timeout=30) as req:
            return req.read(4_000_000)
    return retry(read)


def download_artifact(artifact, run, size, checksum, path):
    info = metadata(f'artifacts/{artifact}')
    require(info['workflow_run']['id'] == run and not info['expired']
            and info['digest'] == 'sha256:' + checksum and info['size_in_bytes'] == size,
            'Missing verified input')

    def transfer():
        with api(f'artifacts/{artifact}/zip') as reply, path.open('wb') as target:
            while chunk := reply.read(4 * 1024**2):
                target.write(chunk)
                require(target.tell() <= size, 'Oversized artifact')
            if target.tell() != size:
                raise OSError('Truncated artifact')
    retry(transfer)
    require(digest(path) == checksum, 'Unexpected artifact hash')


def r3_inputs(updater_only=False):
    path = Path('r3.zip')
    if updater_only:
        # The verified image report already contains the byte-identical updater.
        download_artifact(18225963389, 52717373240, 1167145,
                          '218e36441405fa6899c0cd7b7110ab8e7cc048fc482089b06808e5b74a2be6fd', path)
    else:
        download_artifact(ARTIFACT, 52694249719, LENGTH, R3, path)
    with zipfile.ZipFile(path) as ota:
        updater, cert = ota.read(UPDATER), ota.read(CERT)
    require(hashlib.sha256(updater).hexdigest() ==
            '0510960df6cfb5b2bce75518ad5c35f39da07dc23727a7cd59ed8e2b976a20f7', 'Updater')
    require(hashlib.sha256(cert).hexdigest() ==
            'a4384ba815b9499a5ce349b4e33c1755278873fe2eac150a068823f526e6dbde', 'OTA cert')
    return updater, cert


def original_blocks():
    """Read block zero from the signed r3 non-A/B payload, never from a user device."""
    import brotli
    expected = {
        'system': '61d459ed780278d18a6465d8f9afcf984a4032a17ae90080945983467aacaa2b',
        'product': '75ee87c43920ae830cb7b817e0e80b6e2d468dc1a3f3a70b37c7e0ea5fb2b240',
    }
    blocks = {}
    with zipfile.ZipFile('r3.zip') as ota:
        for part, fingerprint in expected.items():
            ops = ota.read(part + '.transfer.list').decode().splitlines()[4:]
            first = next(op for op in ops if op.startswith('new '))
            require(first.split(',')[1] == '0', 'Missing block zero')
            decoder = brotli.Decompressor()
            data = b''
            with ota.open(part + '.new.dat.br') as stream:
                while len(data) < 4096:
                    buf = stream.read(16384)
                    require(buf, 'Unexpected EOF')
                    data += decoder.process(buf)
            block = data[:4096]
            require(len(block) == 4096 and block[1080:1082] == b'\x53\xef' and
                    hashlib.sha256(block).hexdigest() == fingerprint, 'Wrong ' + part)
            blocks[part + '.block'] = block
    return blocks


def product_payload():
    """Use the exact r3 data, materializing all zeroes even where discard is unreliable."""
    with zipfile.ZipFile('r3.zip') as ota:
        payload = ota.read('product.new.dat.br')
        commands = ota.read('product.transfer.list')
        require(not ota.read('product.patch.dat'), 'Unexpected product patches')
    require(hashlib.sha256(payload).hexdigest() ==
            'd06fc276a07dcec043440fb87dde0b87a0edb794162dc72b3512deda72748062', 'Product data')
    require(hashlib.sha256(commands).hexdigest() ==
            '6b39b0c7a2282b749534dbd34e3e74c033cf6ff966381c94d44a8858282ca88f', 'Product ops')
    lines = commands.decode('ascii').splitlines()
    require(lines[:4] == ['4', '188858', '0', '0'], 'Unexpected transfer version')
    spans = []
    for i in range(4, len(lines)):
        op, spec = lines[i].split()
        parts = [int(x) for x in spec.split(',')]
        require(op in ('new', 'zero', 'erase') and parts[0] == len(parts) - 1
                and parts[0] % 2 == 0, 'Unexpected operation')
        spans.extend(zip(parts[1::2], parts[2::2]))
        if op == 'erase':
            lines[i] = 'zero ' + spec
    end = 0
    for begin, stop in sorted(spans):
        require(begin == end and stop > begin, 'Gap or overlap')
        end = stop
    require(end * 4096 == 2120019968, 'Unexpected product length')
    lines[1] = str(end)
    return {'product.new.dat.br': payload, 'product.patch.dat': b'',
            'product.transfer.list': ('\n'.join(lines) + '\n').encode('ascii')}


def main():
    allowed = ([], ['--boot'], ['--check-r3-images'], ['--restore-r3-blocks'],
               ['--restore-r3-product'])
    require(sys.argv[1:] in allowed, 'Unexpected package')
    check = sys.argv[1][2:] if sys.argv[1:] else 'check-volumes'
    if check == 'boot':
        check = 'check-boot'
    restore = check in ('restore-r3-blocks', 'restore-r3-product')
    script = 'compare-r3.sh' if restore else check + '.sh'
    folder = ci_dir()
    folder.mkdir(mode=0o700)
    os.chdir(folder)
    updater, cert = r3_inputs(updater_only=not restore)
    os.environ.pop('GH_TOKEN', None)
    files = {
        UPDATER: updater,
        'META-INF/com/google/android/updater-script': (HERE / (check + '.edify')).read_bytes(),
        'META-INF/com/android/metadata': b'ota-type=BLOCK\npre-device=gta8\nota-required-cache=0\n',
        script: (HERE / script).read_bytes(),
    }
    if restore:
        files.update(original_blocks())
    if check == 'restore-r3-product':
        files.update(product_payload())
    sign(files, cert, check)


def sign(files, cert, check):
    for rel, sha in DEBS.items():
        pkg = Path(rel).name
        Path(pkg).write_bytes(fetch('https://archive.ubuntu.com/ubuntu/pool/universe/' + rel))
        require(digest(Path(pkg)) == sha, 'Unexpected SignApk tool ' + pkg)
        subprocess.run(['dpkg-deb', '-x', pkg, 'tools'], check=True)

    key = fetch(KEY_URL)  # Public AOSP development key used by our test build.
    require(hashlib.sha1(b'blob %d\0' % len(key) + key).hexdigest() ==
            '586c1bd5cf96f9358f36b37ea98fef93f4d0a8e3', 'Unexpected test fixture')
    Path('ota.pem').write_bytes(cert)
    Path('testkey.pk8').write_bytes(key)
    with zipfile.ZipFile('unsigned.zip', 'x', zipfile.ZIP_DEFLATED) as archive:
        for path, data in files.items():
            stored = path.endswith(('.new.dat.br', '.patch.dat')) or path in (
                'META-INF/com/android/metadata', 'META-INF/com/android/metadata.pb'
            ) and check.startswith('lineage-')
            archive.writestr(path, data, zipfile.ZIP_STORED if stored else zipfile.ZIP_DEFLATED)
    cp = 'tools/usr/share/java/*:tools/usr/share/signapk/signapk.jar'
    out = Path(check + '-SM-X205-DXJ5.zip')
    subprocess.run(['java', '-cp', cp, 'com.android.signapk.SignApk', '-w', 'ota.pem',
                    'testkey.pk8', 'unsigned.zip', str(out)], check=True)
    with zipfile.ZipFile(out) as archive:
        # SignApk -w puts the OTA signature in the ZIP comment, as in r3.
        allowed = {*files, CERT}
        require(set(archive.namelist()) == allowed and len(archive.namelist()) == len(allowed),
                'Unexpected members: ' + str(archive.namelist()))
        require(all(archive.read(name) == buf for name, buf in files.items()), 'Payload changed')
        require(archive.read(CERT) == cert, 'OTA identity changed')
        if check == 'restore-r3-product':
            require(archive.getinfo('product.new.dat.br').compress_type == zipfile.ZIP_STORED
                    and archive.getinfo('product.patch.dat').compress_type == zipfile.ZIP_STORED,
                    'Product streaming format changed')
    blob = out.read_bytes()
    length, magic, comment = struct.unpack('<HHH', blob[-6:])
    require(magic == 65535 and 6 < length <= comment
            and blob[-comment-22:-comment-18] == b'PK\x05\x06'
            and b'PK\x05\x06' not in blob[-comment-18:], 'OTA footer')
    Path('sig.der').write_bytes(blob[-length:-6])
    Path('content.bin').write_bytes(blob[:-comment-2])
    subprocess.run(['openssl', 'cms', '-verify', '-binary', '-inform', 'DER', '-in', 'sig.der',
                    '-content', 'content.bin', '-nointern', '-certfile', 'ota.pem', '-noverify'],
                   stdout=subprocess.DEVNULL, check=True)
    print('Signed OTA package', out.name, out.stat().st_size, digest(out))


if __name__ == '__main__':
    main()
