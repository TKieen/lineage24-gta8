# SPDX-License-Identifier: Apache-2.0
"""Repackage the r3 logical images with the corrected boot. No complete Android build."""
import gzip
import os
from pathlib import Path
import struct
import zipfile

from boot_r3b import DIRECTORIES, parse_cpio
from check_volumes import HERE, UPDATER, CERT, download_artifact, r3_inputs, sign
from recovery_inputs import ci_dir, digest, require
from recovery_only import sha
from recovery_rc2 import NAME as RC2_NAME

SCRIPT = 'META-INF/com/google/android/updater-script'
META = 'META-INF/com/android/metadata'
NAME = 'lineage-24.0-UNOFFICIAL-gta8-r3b-clean'
BOOT_SHA = 'b46d8847275aaa3ec2afd4c8a8f72e04cb265fa4f013fbd364862adf04bf53e5'
SIZES = {'system': 1803411456, 'product': 2120019968, 'vendor': 1032085504, 'system_ext': 989319168}


def deterministic_ranges(data, size):
    lines = data.decode('ascii').splitlines()
    require(lines[0] == '4' and lines[2:4] == ['0','0'], 'Not a full OTA')
    spans = []
    for i in range(4, len(lines)):
        op, spec = lines[i].split()
        v = [int(x) for x in spec.split(',')]
        require(op in ('new','zero','erase') and v[0] == len(v) - 1 and not v[0]%2, 'Command')
        spans.extend(zip(v[1::2], v[2::2]))
        if op == 'erase':
            lines[i] = 'zero ' + spec
    end = 0
    for i, j in sorted(spans):
        require(i == end and i < j, 'Overlapping or missing extents')
        end = j
    require(end * 4096 == size, 'Image size')
    lines[1] = str(end)
    return ('\n'.join(lines)+'\n').encode('ascii')


def clean_script(script):
    require(sha(script) == '411f200ecc69a959f53d0dbb3b672970146f12890c7eff30c2a462fffcced60e',
            'Unknown installer')
    original = script.decode()
    header = original[:original.index('package_extract_dir("install"')]
    header = header.replace('r3 / recovery RC1', 'r3b / clean install')
    images = original[original.index('# --- Start patching dynamic partitions ---'):
                      original.index('# --- End patching dynamic partitions ---')]
    require(images.count('block_image_update(') == 4 and 'Expected SM-X205' in header and
            'X205XXS5DXJ5' in header, 'Model gate or image count')
    verify = '''
ui_print("Verifying system, product, vendor and system_ext...");
assert(package_extract_file("check-installed.sh", "/tmp/check-installed.sh"));
ifelse(run_program("/system/bin/sh", "/tmp/check-installed.sh", "logical", map_partition("system"), map_partition("product"), map_partition("vendor"), map_partition("system_ext")) == "0",
    ui_print(read_file("/tmp/gta8-install-check")),
    (ui_print(read_file("/tmp/gta8-install-check")); abort("Logical verification failed. Stay in recovery.")));
assert(package_extract_file("boot.img", "/dev/block/by-name/boot") || abort("Boot write failed."));
assert(package_extract_file("vbmeta.img", "/dev/block/by-name/vbmeta") || abort("VBMeta write failed."));
ifelse(run_program("/system/bin/sh", "/tmp/check-installed.sh", "physical") == "0",
    ui_print(read_file("/tmp/gta8-install-check")),
    (ui_print(read_file("/tmp/gta8-install-check")); abort("Boot pair verification failed.")));
set_progress(1.000000);
ui_print("r3b images verified.");
'''
    result = header + images + verify
    require('backuptool' not in result and 'mount(' not in result[len(header):]
            and 'by-name/recovery' not in result and 'format(' not in result, 'Unexpected writes')
    return result.encode()


def main():
    root = ci_dir()
    root.mkdir(mode=0o700)
    os.chdir(root)
    updater, cert = r3_inputs()
    download_artifact(18227803065, 52721529424, 14991526,
                      '351fa6cd7533dff5a9f2a94cfd4c969dd85012449491a4436e68341814277cbf',
                      Path('boot-only.zip'))
    download_artifact(18223610556, 52708434182, 67108864,
                      'cf04f023add70546e373e1f82c6843310101fc67f447dd088fdf391a0a01e407',
                      Path(RC2_NAME))
    os.environ.pop('GH_TOKEN', None)
    with zipfile.ZipFile('boot-only.zip') as source:
        boot = source.read('boot.img')
    require(sha(boot) == BOOT_SHA, 'Boot mismatch')
    klen, _, rlen = struct.unpack_from('<III', boot, 8)
    start = 2048 + ((klen+2047)//2048)*2048
    tree = parse_cpio(gzip.decompress(boot[start:start+rlen]))
    require(all(tree[x] == (0o40755, b'') for x in DIRECTORIES), 'Boot directories missing')
    with zipfile.ZipFile('r3.zip') as source:
        files = {item:source.read(item) for item in source.namelist()
                 if item not in (CERT,'boot.img','recovery.img') and not item.startswith('install/')}
    require(files[UPDATER] == updater and sha(files['vbmeta.img']) ==
            '390ba96a5c38bdec54dea43ed3ddb927b32ef6ba40172745e54654a6ba75b378', 'Unverified source')
    files[SCRIPT] = clean_script(files[SCRIPT])
    files['boot.img'] = boot
    files['recovery.img'] = Path(RC2_NAME).read_bytes()
    files['check-installed.sh'] = (HERE/'check-installed.sh').read_bytes()
    for image, length in SIZES.items():
        key = image + '.transfer.list'
        files[key] = deterministic_ranges(files[key], length)
    # SignApk writes stored members in sorted order, preserving r3's metadata layout.
    sign(files, cert, NAME)
    ota = Path(NAME+'-SM-X205-DXJ5.zip')
    with zipfile.ZipFile(ota) as z, ota.open('rb') as stream:
        for name, offset, size in ((META,69,335),(META+'.pb',472,214)):
            info = z.getinfo(name)
            stream.seek(info.header_offset + 26)
            length, extra = struct.unpack('<HH',stream.read(4))
            require(info.header_offset + 30 + length + extra == offset and info.file_size == size
                    and info.compress_type == 0, 'Metadata offset mismatch')
        for image in SIZES:
            for ext in ('.new.dat.br','.patch.dat'):
                require(z.getinfo(image+ext).compress_type == 0, 'Must be stored without compression')
    print('Verified clean r3b', ota.stat().st_size, digest(ota))


if __name__ == '__main__':
    main()
