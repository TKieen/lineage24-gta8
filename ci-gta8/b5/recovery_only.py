# SPDX-License-Identifier: Apache-2.0
"""Rebuild only a single SM-X205 recovery on a hosted runner, using frozen r2 components."""
import hashlib
import json
from pathlib import Path
import struct
import subprocess
import sys

from recovery_inputs import (ARTIFACT, DEV_PUBLIC_SHA, KEY_NAME, OTA_SHA, RECOVERY_SHA, RUN,
                             TOOLS, ci_dir, digest, require)
from dxj5_avb import load_tool, signed

HERE = Path(__file__).resolve().parent
NAME = 'lineage-24.0-recovery-gta8-SM-X205-DXJ5-B5-r2-RC1.img'
PAGE = 2048
CAPACITY = 67108864
TABLE = HERE / 'x205-dxj5-public.dtbo'
ORIGIN = HERE / 'table-origin.json'
TABLE_SHA = 'fb782cf3b6819844cb00b213f74bf2ca7d408e372948c1cc65d11fcb840b0743'
ORIGIN_SHA = '3c25ecfaa4f6498c515a73b0d61ff4c4ab2fe005e4d83985d44df8fc5b54cd54'
ORIGINAL = 'SRPUI28B006'
DXJ5 = 'SRPUI28A005'
CMDLINE = 'console=ttyS1,115200n8'
OS_VERSION = 570425771
KERNEL = '692f398e7aadd61494f14aa2464f7adf08008e1fd6ed18c75105a2b22a2cffca'
INPUTS = {
    'kernel': (32800792, KERNEL),
    'ramdisk': (14141471, '2e443dbd792c7240340d6bea876da33c6c8157a3f93e079210822bfb23d69177'),
    'dtb': (163537, 'c96758a62983ad553f2cbd07ac7962c4f32c23bd8a7019636d4bed37599da44d'),
}
PROP = 'com.android.build.recovery.fingerprint'


def sha(data):
    return hashlib.sha256(data).hexdigest()


def check_table():
    require(digest(ORIGIN) == ORIGIN_SHA and digest(TABLE) == TABLE_SHA, 'Public DXJ5 input changed')
    origin = json.loads(ORIGIN.read_bytes())
    require((origin['model'], origin['region'], origin['build'], origin['board']) ==
            ('SM-X205', 'XEV', 'X205XXS5DXJ5', DXJ5), 'Wrong Samsung reference')
    data = TABLE.read_bytes()
    require(len(data) == 564970 and struct.unpack_from('>8I', data) ==
            (0xd7b7ab1e, len(data), 32, 32, 5, 32, PAGE, 0), 'Bad DT table')
    end = 192
    require(len(origin['overlays']) == 5, 'Missing reference overlays')
    for i, entry in enumerate(origin['overlays']):
        n, off, hw, rev = struct.unpack_from('>4I', data, 32 + i*32)
        require((i, n, off, hw, rev) == tuple(entry[k] for k in
                ('index', 'bytes', 'offset', 'id', 'revision')) and off == end, 'Incorrect DT entry')
        require(struct.unpack_from('>II', data, off) == (0xd00dfeed, n)
                and sha(data[off:off+n]) == entry['sha256'], 'Invalid FDT entry')
        end += n
    require(end == len(data), 'Unexpected trailing data')
    return data


def layout(raw, board):
    """Parse the v2 layout independently from mkbootimg and verify all original bytes."""
    require(board in (ORIGINAL, DXJ5) and len(raw) == CAPACITY and raw[:8] == b'ANDROID!',
            'Wrong partition size or boot format')
    require(struct.unpack_from('<10I', raw, 8) == (32800792, 32768, 14141471, 16777216, 0, 0,
            256, PAGE, 2, OS_VERSION), 'Kernel, addresses, page, OS version or patch changed')
    require(raw[48:64] == board.encode().ljust(16, b'\0')
            and raw[64:576] == CMDLINE.encode().ljust(512, b'\0')
            and not any(raw[596:1632]) and not any(raw[1660:PAGE]), 'Unexpected header fields')
    expected = (564970, 46948352) if board == DXJ5 else (0, 0)
    require(struct.unpack_from('<IQIIQ', raw, 1632) == (*expected, 1660, 163537, 32505856),
            'Recovery DTBO boundaries or DTB address changed')
    parts = {}
    pos = PAGE
    # Android boot header v2 defines this legacy identifier over all five components.
    image_id = hashlib.sha1()
    for name in ('kernel', 'ramdisk', 'second', 'recovery_dtbo', 'dtb'):
        if name == 'recovery_dtbo':
            n, reference = expected[0], TABLE_SHA
        else:
            n, reference = INPUTS.get(name, (0, ''))
        data = raw[pos:pos+n]
        image_id.update(data)
        image_id.update(struct.pack('<I', n))
        if n:
            require(sha(data) == reference, 'Wrong payload in ' + name)
            parts[name] = data
        aligned = (pos + n + PAGE - 1) // PAGE * PAGE
        require(not any(raw[pos+n:aligned]), 'Nonzero page padding')
        pos = aligned
    require(raw[576:596] == image_id.digest(), 'Unexpected boot header ID')
    require(pos == (47677440 if board == DXJ5 else 47112192), 'Unexpected end of raw image')
    return pos, parts


def verify_metadata(tool, raw, end):
    foot = tool.AvbFooter(raw[-64:])
    offset = (end + 4095) // 4096 * 4096
    require((foot.original_image_size, foot.vbmeta_offset, foot.vbmeta_size) ==
            (end, offset, 2176) and not any(raw[end:offset]), 'Unexpected AVB layout')
    block = raw[offset:offset+foot.vbmeta_size]
    _, _, descs = signed(tool, block, DEV_PUBLIC_SHA)
    h = tool.AvbVBMetaHeader(block[:256])
    require(h.algorithm_type == 2 and h.rollback_index_location == 0 and
            (h.required_libavb_version_major, h.required_libavb_version_minor) == (1, 0)
            and not any(raw[offset+foot.vbmeta_size:-64]), 'Changed AVB profile')
    hashes = [d for d in descs if isinstance(d, tool.AvbHashDescriptor)]
    props = {d.key: d.value for d in descs if isinstance(d, tool.AvbPropertyDescriptor)}
    require(len(descs) == 2 and len(hashes) == 1 and props == {PROP: b''}, 'Changed metadata')
    d = hashes[0]
    require(d.partition_name == 'recovery' and d.image_size == end and d.hash_algorithm == 'sha256'
            and d.flags == 0 and d.salt.hex() == KERNEL
            and hashlib.sha256(d.salt + raw[:end]).digest() == d.digest,
            'Recovery hash verification failed')


def invoke(root, program, *args):
    # Only mkbootimg imports its own pinned sibling module.
    flags = ['-E', '-s', '-B'] if program == 'mkbootimg.py' else ['-I', '-B']
    subprocess.run([sys.executable, *flags, str(root/program), *map(str, args)],
                   cwd=root, check=True, stdout=subprocess.DEVNULL)


def unpack(root, tool, image, board):
    raw = image.read_bytes()
    end, parts = layout(raw, board)
    verify_metadata(tool, raw, end)
    invoke(root, 'avbtool.py', 'verify_image', '--image', image, '--key', root/KEY_NAME)
    out = image.parent/'pieces'
    invoke(root, 'unpack_bootimg.py', '--boot_img', image, '--out', out)
    require({p.name for p in out.iterdir()} == set(parts), 'Unpack result contains unexpected components')
    for name, expected in parts.items():
        require((out/name).read_bytes() == expected, 'Independent unpack mismatch: ' + name)
    return out


def assemble(root, inputs, board):
    require(root == ci_dir() and board in (ORIGINAL, DXJ5), 'Only the pinned runner profile can sign')
    folder = root/('control' if board == ORIGINAL else 'dxj5')
    folder.mkdir()
    image = folder/'recovery.img'
    args = ['--header_version', '2', '--base', '0', '--pagesize', str(PAGE),
            '--kernel_offset', '0x00008000', '--ramdisk_offset', '0x01000000',
            '--second_offset', '0', '--tags_offset', '0x00000100', '--dtb_offset', '0x01f00000',
            '--cmdline', CMDLINE, '--board', board, '--os_version', '17.0.0',
            '--os_patch_level', '2026-11-01', '--kernel', inputs/'kernel',
            '--ramdisk', inputs/'ramdisk', '--dtb', inputs/'dtb', '--output', image]
    if board == DXJ5:
        args += ['--recovery_dtbo', TABLE]
    invoke(root, 'mkbootimg.py', *args)
    invoke(root, 'avbtool.py', 'add_hash_footer', '--image', image,
           '--partition_name', 'recovery', '--partition_size', CAPACITY,
           '--algorithm', 'SHA256_RSA4096', '--key', root/KEY_NAME,
           '--hash_algorithm', 'sha256', '--salt', KERNEL, '--prop', PROP + ':')
    return image


def main():
    root = ci_dir()
    table = check_table()
    for name, expected in TOOLS.items():
        require(digest(root/name) == expected, 'Unexpected tool: ' + name)
    tool = load_tool(root/'avbtool.py')
    original = root/'input/recovery.img'
    original.parent.mkdir()
    (root/'r2.img').rename(original)
    require(digest(original) == RECOVERY_SHA, 'Unexpected input')
    parts = unpack(root, tool, original, ORIGINAL)
    control = assemble(root, parts, ORIGINAL)
    require(control.read_bytes() == original.read_bytes(), 'Baseline is not byte-identical to the r2 artifact')
    print('PASS: reproduced the original signed 64 MiB recovery byte for byte.', flush=True)
    candidate = assemble(root, parts, DXJ5)
    output = unpack(root, tool, candidate, DXJ5)
    require((output/'recovery_dtbo').read_bytes() == table, 'Stock DTBO differs')
    for n in INPUTS:
        require((parts/n).read_bytes() == (output/n).read_bytes(), 'Changed ' + n)
    require(digest(candidate) != RECOVERY_SHA, 'Original input passed through')
    dst = root/'publish'/NAME
    dst.parent.mkdir()
    candidate.rename(dst)
    sha256 = digest(dst)
    report = dict(name=NAME, bytes=dst.stat().st_size, sha256=sha256, run=RUN, artifact=ARTIFACT,
                  original_ota=OTA_SHA, original_recovery=RECOVERY_SHA, board=DXJ5, header=2,
                  overlays=5, table_sha256=TABLE_SHA, raw_image_bytes=47677440,
                  kernel=KERNEL, ramdisk=INPUTS['ramdisk'][1], dtb=INPUTS['dtb'][1],
                  avb_key_sha256=DEV_PUBLIC_SHA, avb_flags=0, rollback_index=0,
                  original_reproduced=True, signed_with_samsung_key=False, hardware_tested=False)
    print(json.dumps(report, sort_keys=True))
    print('PASS: verified all five overlays, header ID, AVB and exact kernel, ramdisk and DTB bytes.')
    import os
    with open(os.environ['GITHUB_STEP_SUMMARY'], 'a', encoding='utf8') as f:
        print('### SM-X205 DXJ5 B5 · standalone recovery RC1', file=f)
        print(f'Input run {RUN}, artifact {ARTIFACT}. Original recovery reproduced byte for byte.', file=f)
        print(f'\nOutput {NAME} ({CAPACITY:,} bytes)\n\nSHA-256 {sha256}', file=f)
        print('\nBoard SRPUI28A005 with the stock 564,970-byte recovery DTBO table. Five entries verified.', file=f)
        print('\nAVB SHA256_RSA4096 with the r2 Android development key. No Samsung signing or hardware boot test.', file=f)
        print('\nThe r2 OTA, boot, vbmeta and modem are unchanged. No flash operation.', file=f)


if __name__ == '__main__':
    main()
