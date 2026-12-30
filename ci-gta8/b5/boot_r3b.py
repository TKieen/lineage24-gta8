# SPDX-License-Identifier: Apache-2.0
"""Build only the SM-X205 DXJ5 r3b boot image and a recovery installer."""
import gzip
import os
from pathlib import Path
import zipfile

from check_volumes import HERE, UPDATER, r3_inputs, sign
from recovery_inputs import ci_dir, digest, fetch_tools, require
from recovery_only import CAPACITY, CMDLINE, DXJ5, KERNEL, KEY_NAME, PAGE, invoke, sha

DIRECTORIES = ('debug_ramdisk', 'dev', 'metadata', 'mnt', 'proc', 'second_stage_resources', 'sys')
ORIGINAL = '63ccdbb5e255d29e866c8c02164108212cb1e3b3f53e94a780c806e7622d26bd'
VBMETA = '390ba96a5c38bdec54dea43ed3ddb927b32ef6ba40172745e54654a6ba75b378'


def parse_cpio(raw):
    pos = 0
    entries = {}
    while True:
        rec = raw[pos:pos+110]
        require(rec.startswith(b'070701'), 'Expected newc')
        mode = int(rec[14:22], 16)
        length, n = int(rec[54:62], 16), int(rec[94:102], 16)
        require(int(rec[22:38], 16) == 0 and n > 1, 'Non-root owner or empty name')
        name = raw[pos+110:pos+109+n].decode('ascii')
        data = (pos+110+n+3)&~3
        pos = (data+length+3)&~3
        if name == 'TRAILER!!!':
            require(length == 0 and not any(raw[pos:]), 'Extra archive contents')
            return entries
        require(name not in entries and pos <= len(raw), 'Duplicate or truncated entry')
        entries[name] = (mode, raw[data:data+length])


def encode_cpio(entries):
    result = bytearray()
    records = [(n, *entries[n]) for n in sorted(entries)] + [('TRAILER!!!', 0o755, b'')]
    for i, (name, mode, body) in enumerate(records, 300000):
        item = name.encode('ascii') + b'\0'
        fields = (i, mode, 0, 0, 1, 0, len(body), 0, 0, 0, 0, len(item), 0)
        result.extend(b'070701' + b''.join(b'%08x' % x for x in fields) + item)
        result.extend(bytes(-len(result)%4))
        result.extend(body)
        result.extend(bytes(-len(result)%4))
    # Android mkbootfs pads this newc stream to a 256-byte boundary.
    return bytes(result) + bytes(-len(result)%256)


def repair_cpio(raw):
    require(sha(raw) == 'b49ec5862e84e6b2c187fd88da73f086c4b32a11b85e6ffe3814f51becf9ae8d',
            'Unexpected r3 ramdisk')
    entries = parse_cpio(raw)
    require(set(entries) == {'init', 'fstab.ums512_25c10'} and encode_cpio(entries) == raw,
            'Original archive did not round-trip')
    for name in DIRECTORIES:
        entries[name] = (0o40755, b'')
    result = encode_cpio(entries)
    require(len(result) == 2749696 and parse_cpio(result) == entries, 'Invalid first-stage archive')
    return result


def assemble(root, inputs, directory):
    out = root/directory
    out.mkdir()
    boot = out/'boot.img'
    invoke(root, 'mkbootimg.py', '--header_version', '2', '--base', '0', '--pagesize', PAGE,
           '--kernel_offset', '0x00008000', '--ramdisk_offset', '0x01000000', '--second_offset', '0',
           '--tags_offset', '0x00000100', '--dtb_offset', '0x01f00000', '--cmdline', CMDLINE,
           '--board', DXJ5, '--os_version', '17.0.0', '--os_patch_level', '2026-11-01',
           '--kernel', inputs/'kernel', '--ramdisk', inputs/'ramdisk', '--dtb', inputs/'dtb',
           '--output', boot)
    invoke(root, 'avbtool.py', 'add_hash_footer', '--image', boot, '--partition_name', 'boot',
           '--partition_size', CAPACITY, '--algorithm', 'SHA256_RSA4096', '--key', root/KEY_NAME,
           '--salt', KERNEL, '--prop', 'com.android.build.boot.os_version:17',
           '--prop', 'com.android.build.boot.fingerprint:', '--rollback_index', '0')
    invoke(root, 'avbtool.py', 'verify_image', '--image', boot, '--key', root/KEY_NAME)
    return boot


def main():
    root = ci_dir()
    root.mkdir(mode=0o700)
    os.chdir(root)
    updater, cert = r3_inputs()
    os.environ.pop('GH_TOKEN', None)
    fetch_tools(root)
    with zipfile.ZipFile('r3.zip') as ota:
        raw = ota.read('boot.img')
        require(sha(raw) == ORIGINAL and sha(ota.read('vbmeta.img')) == VBMETA, 'Wrong r3 boot pair')
    old = root/'original'/'boot.img'
    old.parent.mkdir()
    old.write_bytes(raw)
    inputs = root/'parts'
    invoke(root, 'unpack_bootimg.py', '--boot_img', old, '--out', inputs)
    require(digest(assemble(root, inputs, 'control')) == ORIGINAL, 'Cannot reproduce r3 boot')
    print('Control reproduced the signed original boot exactly.', flush=True)
    cpio = repair_cpio(gzip.decompress((inputs/'ramdisk').read_bytes()))
    (inputs/'ramdisk').write_bytes(gzip.compress(cpio, compresslevel=9, mtime=0))
    patched = assemble(root, inputs, 'fixed')
    new = patched.read_bytes()
    require(len(new) == CAPACITY and new[:16] == raw[:16] and new[20:576] == raw[20:576]
            and new[596:PAGE] == raw[596:PAGE], 'Unexpected header change')
    dest = root/'verify'
    invoke(root, 'unpack_bootimg.py', '--boot_img', patched, '--out', dest)
    require(set(p.name for p in dest.iterdir()) == {'kernel', 'ramdisk', 'dtb'}, 'Unexpected components')
    for name in ('kernel', 'ramdisk', 'dtb'):
        require(digest(dest/name) == digest(inputs/name), 'Component mismatch: ' + name)
    require(gzip.decompress((dest/'ramdisk').read_bytes()) == cpio, 'Ramdisk mismatch')
    print('Seven first-stage directories restored. Boot SHA256', sha(new))
    files = {
        UPDATER: updater,
        'META-INF/com/google/android/updater-script': (HERE/'boot-r3b.edify').read_bytes(),
        'META-INF/com/android/metadata': b'ota-type=BLOCK\npre-device=gta8\nota-required-cache=0\n',
        'boot-r3b.sh': (HERE/'boot-r3b.sh').read_bytes().replace(b'@BOOT_SHA256@', sha(new).encode()),
        'boot.img': new,
    }
    sign(files, cert, 'boot-r3b')


if __name__ == '__main__':
    main()
