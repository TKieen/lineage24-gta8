# SPDX-License-Identifier: Apache-2.0
"""Add a volatile recovery crash report for the previous DXJ5 boot."""
from recovery_rc2 import build_image, update_contexts
from recovery_only import sha
from recovery_inputs import require

NAME = 'lineage-24.0-recovery-gta8-SM-X205-DXJ5-B5-RC3b.img'
LOGS = {
    'console': '/sys/fs/pstore/console-ramoops-0',
    'legacy': '/sys/fs/pstore/console-ramoops',
    'panic': '/sys/fs/pstore/dmesg-ramoops-0',
    'last': '/proc/last_kmsg',
}

def collect_logs(rc1):
    """Use init's supported copy action and the ordinary recovery log type in RAM."""
    src = update_contexts(rc1)
    require(sha(src) == '99d1b689a2cfb95b8dfbed0f41f4faab3449ac000e8800240d39550c1b934a1a',
            'Does not reproduce the verified RC2 archive')
    start = 0
    dst = bytearray()
    touched = []
    while True:
        header = bytearray(src[start:start+110])
        require(header[:6] == b'070701', 'Invalid newc header')
        n, size = int(header[94:102], 16), int(header[54:62], 16)
        name = src[start+110:start+109+n].decode()
        data = (start+110+n+3)&~3
        content = src[data:data+size]
        if name == 'system/etc/init/hw/init.rc':
            require(sha(content) == '53864e9e36d08e1d33f63c009a2ecf6a1f92ee0cc1de5a507bdf9a5a5517b550',
                    'Unexpected recovery init')
            mount = b'    mount pstore pstore /sys/fs/pstore\n'
            require(content.count(mount) == 1 and b'mount tmpfs tmpfs /tmp' in content.split(mount)[0],
                    'Expected RAM-backed temporary storage before pstore')
            copy = ''.join(f'    copy {path} /tmp/gta8-previous-{key}\n'
                           for key,path in LOGS.items())
            content = content.replace(mount, mount + copy.encode())
            touched.append(name)
        if name == 'vendor_file_contexts':
            require(sha(content) == 'f25846140ee646e5d9f2b1806a9c06dd16b8832e146c04e9780faae778b5d73d',
                    'Unexpected RC2 labels')
            # These four private recovery logs use the same file type as last_kmsg.
            for key in LOGS:
                content += f'/tmp/gta8-previous-{key} -- u:object_r:cache_recovery_file:s0\n'.encode()
            # Apply the same early-node labelling as RC2 to the two OEM boot inputs
            # needed for readback. Neither partition is written by this recovery change.
            content += (b'/dev/block/mmcblk0p(42|43) -b u:object_r:block_device:s0\n'
                        b'/dev/block/by-name/dtbo -b u:object_r:dtbo_block_device:s0\n'
                        b'/dev/block/by-name/socko -b u:object_r:mmcblk_device:s0\n')
            touched.append(name)
        header[54:62] = f'{len(content):08x}'.encode()
        dst.extend(header + src[start+110:data] + content)
        dst.extend(bytes(-len(dst)%4))
        start = (data+size+3)&~3
        if name == 'TRAILER!!!':
            break
    require(not any(src[start:]) and touched == ['system/etc/init/hw/init.rc', 'vendor_file_contexts'],
            'Unexpected file set')
    return bytes(dst) + bytes(-len(dst)%512)


if __name__ == '__main__':
    build_image(NAME, collect_logs)
