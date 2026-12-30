# SPDX-License-Identifier: Apache-2.0
"""Private DXJ5 USB recovery, stock ADB authentication and unmodified Android policy."""
import base64
import json
import os
from pathlib import Path
import re
import shutil
import subprocess

from check_volumes import HERE, UPDATER, r3_inputs, sign
from recovery_inputs import ci_dir, require
from recovery_only import sha
from recovery_rc2 import build_image, update_contexts

NAME = 'lineage-24.0-recovery-gta8-SM-X205-DXJ5-B5-RC4.img'
INSTALL = 'install-rc4'
LOG_FILES = ['console-ramoops-0', 'console-ramoops', 'dmesg-ramoops-0', 'dmesg-ramoops-1']


def configure(rc1, public):
    src = update_contexts(rc1)
    require(sha(src) == '99d1b689a2cfb95b8dfbed0f41f4faab3449ac000e8800240d39550c1b934a1a',
            'Unexpected base recovery')
    start = 0
    dst = bytearray()
    edits = []
    while True:
        header = bytearray(src[start:start+110])
        require(header[:6] == b'070701', 'Invalid newc header')
        n, size = int(header[94:102], 16), int(header[54:62], 16)
        name = src[start+110:start+109+n].decode()
        data = (start+110+n+3)&~3
        body = src[data:data+size]
        if name == 'adb_keys':
            require(body == b'/product/etc/security/adb_keys' and
                    int(header[14:22], 16) & 0o170000 == 0o120000, 'Unexpected ADB layout')
            header[14:22] = b'000081a4'  # One regular 0644 file in the recovery ramdisk.
            body = public + b' dxj5-recovery\n'
            edits.append(name)
        if name == 'system/etc/init/hw/init.rc':
            require(sha(body) == '53864e9e36d08e1d33f63c009a2ecf6a1f92ee0cc1de5a507bdf9a5a5517b550',
                    'Unexpected recovery init')
            mount = b'    mount pstore pstore /sys/fs/pstore\n'
            require(body.count(mount) == 1, 'Missing pstore')
            # Android's normal system/log ownership for kernel reports. Only this boot.
            lines = ['    chown system log /sys/fs/pstore', '    chmod 0550 /sys/fs/pstore']
            for entry in LOG_FILES:
                lines.extend(['    chown system log /sys/fs/pstore/' + entry,
                              '    chmod 0440 /sys/fs/pstore/' + entry])
            body = body.replace(mount, mount + ('\n'.join(lines) + '\n').encode())
            edits.append(name)
        if name == 'vendor_file_contexts':
            require(sha(body) == 'f25846140ee646e5d9f2b1806a9c06dd16b8832e146c04e9780faae778b5d73d',
                    'Unexpected RC2 labels')
            body += (b'/dev/block/mmcblk0p(42|43) -b u:object_r:block_device:s0\n'
                     b'/dev/block/by-name/dtbo -b u:object_r:dtbo_block_device:s0\n'
                     b'/dev/block/by-name/socko -b u:object_r:mmcblk_device:s0\n')
            edits.append(name)
        if name == 'prop.default':
            require({b'ro.adb.secure=1', b'ro.secure=1', b'ro.debuggable=0', b'ro.build.type=user'}
                    <= set(body.splitlines()), 'Expected authenticated user recovery')
        header[54:62] = f'{len(body):08x}'.encode()
        dst.extend(header + src[start+110:data] + body)
        dst.extend(bytes(-len(dst)%4))
        start = (data+size+3)&~3
        if name == 'TRAILER!!!':
            break
    require(not any(src[start:]) and edits == ['adb_keys', 'system/etc/init/hw/init.rc',
                                              'vendor_file_contexts'], 'Unexpected file set')
    return bytes(dst) + bytes(-len(dst)%512)


def main():
    os.umask(0o077)
    target = ci_dir().with_name('private-rc4')
    target.mkdir(mode=0o700)
    os.chdir(target)
    inputs = json.loads(os.environ.pop('RC4_PROVISIONING'))
    public = inputs['adb_public'].encode('ascii')
    password = inputs['transport']
    require(len(public) == 700 and len(base64.b64decode(public, validate=True)) == 524 and
            re.fullmatch('[a-f0-9]{64}', password), 'Invalid private delivery input')
    archiver = shutil.which('7zz') or shutil.which('7z')
    require(archiver, 'Missing archive tool')
    updater, cert = r3_inputs(updater_only=True)
    build_image(NAME, lambda data: configure(data, public))
    image = (ci_dir()/'publish'/NAME).read_bytes()
    guard = (HERE/'install-rc4.sh').read_bytes().replace(b'@RC4_SHA256@', sha(image).encode())
    files = {
        UPDATER: updater,
        'META-INF/com/google/android/updater-script': (HERE / 'install-rc4.edify').read_bytes(),
        'META-INF/com/android/metadata': b'ota-type=BLOCK\npre-device=gta8\nota-required-cache=0\n',
        'install-rc4.sh': guard,
        'recovery.img': image,
    }
    sign(files, cert, INSTALL)
    archive = Path('gta8-rc4.7z')
    result = subprocess.run([archiver, 'a', '-t7z', '-mx=0', '-mhe=on', '-p'+password,
                             str(archive), 'install-rc4-SM-X205-DXJ5.zip'],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    require(result.returncode == 0 and archive.is_file(), 'Private packaging failed')
    print('Created protected installer', sha(archive.read_bytes()))


if __name__ == '__main__':
    main()
