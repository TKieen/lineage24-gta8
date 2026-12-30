# SPDX-License-Identifier: Apache-2.0
"""Rebuild the RC1 ramdisk with the early eMMC file contexts for SM-X205 XEV DXJ5."""
import gzip
import os
from pathlib import Path
import struct

from dxj5_avb import load_tool
from recovery_inputs import api, ci_dir, digest, fetch_tools, metadata, require, retry
from recovery_only import (CAPACITY, DXJ5, KEY_NAME, PAGE, assemble, check_table, invoke,
                           sha, unpack, verify_metadata)

RC1 = 'a1b74a944d64f9ba2e6dbe7ec08196066efd129944346ec5d1f7a7b3498940d4'
NAME = 'lineage-24.0-recovery-gta8-SM-X205-DXJ5-B5-RC2.img'
ARTIFACT = 18216700885
CONTEXTS = Path(__file__).with_name('rc2-contexts')


def source(root):
    info = metadata(f'artifacts/{ARTIFACT}')
    require(info['workflow_run']['id'] == 52691804403 and not info['expired']
            and info['size_in_bytes'] == CAPACITY and info['digest'] == 'sha256:' + RC1,
            'The verified RC1 input is not available')
    def read():
        with api(f'artifacts/{ARTIFACT}/zip') as stream:
            data = stream.read(CAPACITY + 1)
        if len(data) != CAPACITY:
            raise OSError('Wrong image length')
        return data
    raw = retry(read)
    require(sha(raw) == RC1, 'Wrong RC1 image')
    path = root / 'rc1' / 'recovery.img'
    path.parent.mkdir(parents=True)
    path.write_bytes(raw)
    return path


def update_contexts(raw):
    # newc records in the frozen RC1. Preserve original names, modes, inode numbers,
    # timestamps, owners, relative alignment and payloads of every other file.
    require(sha(raw) == '77b72df33b626f90150167f72ac9480797c4018aa97700ece73fad154f01b858',
            'Unexpected RC1 cpio')
    start, length, data, end = 33506372, 132513, 33506504, 33643300
    require(raw[start:start+6] == b'070701' and int(raw[start+54:start+62], 16) == length
            and raw[start+110:data].rstrip(b'\0') == b'vendor_file_contexts'
            and raw[end-14:end].rstrip(b'\0') == b'TRAILER!!!'
            and not any(raw[end:]), 'Unexpected newc boundaries')
    original = raw[data:data+length]
    require(sha(original) == '327ae6ca308208539f5272d8230e05150aa1c894703214366b7f51596f8bbce8',
            'Unexpected RC1 context file')
    extra = CONTEXTS.read_bytes()
    require(sha(extra) == '7dffe45cd5f3bcb7dfc1e903fb5353ebe48ac6a5dfa6900cc4f583369547cbdf'
            and original.endswith(b'\n'), 'Unexpected context rules')
    content = original + extra
    header = raw[:start+54] + f'{len(content):08x}'.encode() + raw[start+62:data]
    out = header + content + bytes(-len(content) % 4) + raw[(data+length+3)&~3:end]
    return out + bytes(-len(out) % 512)


def main():
    root = ci_dir()
    table = check_table()
    original = source(root)
    os.environ.pop('GH_TOKEN', None)
    fetch_tools(root)
    tool = load_tool(root / 'avbtool.py')
    pieces = unpack(root, tool, original, DXJ5)
    ramdisk = pieces / 'ramdisk'
    cpio = update_contexts(gzip.decompress(ramdisk.read_bytes()))
    packed = gzip.compress(cpio, compresslevel=9, mtime=0)
    require(0 < len(packed) < 15 * 1024**2, 'Ramdisk does not fit the DXJ5 load window')
    ramdisk.write_bytes(packed)
    image = assemble(root, pieces, DXJ5)
    raw = image.read_bytes()
    base = original.read_bytes()

    def aligned(n):
        return (n + PAGE - 1) // PAGE * PAGE

    dtbo_start = PAGE + aligned((pieces/'kernel').stat().st_size) + aligned(len(packed))
    end = dtbo_start + aligned(len(table)) + aligned((pieces/'dtb').stat().st_size)
    header = bytearray(base[:PAGE])
    struct.pack_into('<I', header, 16, len(packed))
    struct.pack_into('<Q', header, 1636, dtbo_start)
    header[576:596] = raw[576:596]  # mkbootimg updates the component ID.
    require(len(raw) == CAPACITY and raw[:PAGE] == header, 'Unexpected header change')
    verify_metadata(tool, raw, end)
    invoke(root, 'avbtool.py', 'verify_image', '--image', image, '--key', root/KEY_NAME)
    out = image.parent/'unpacked'
    invoke(root, 'unpack_bootimg.py', '--boot_img', image, '--out', out)
    for item in ('kernel', 'ramdisk', 'recovery_dtbo', 'dtb'):
        require((out/item).read_bytes() == (pieces/item).read_bytes(), 'Changed ' + item)
    require(gzip.decompress((out/'ramdisk').read_bytes()) == cpio, 'Ramdisk round trip failed')
    target = root / 'publish' / NAME
    target.parent.mkdir()
    image.rename(target)
    print('RC2 verified. Only vendor_file_contexts changed in the ramdisk.')
    print(NAME, CAPACITY, digest(target))


if __name__ == '__main__':
    main()
