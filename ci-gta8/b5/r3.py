# SPDX-License-Identifier: Apache-2.0
"""Wire the verified standalone X205 RC1 into the signed r3 full non-A/B OTA."""
import argparse
import bz2
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import struct
import sys
import zipfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import dxj5_avb as b5
from dxj5_avb import require, sha

RUN = 52691804403
ARTIFACT = 18216700885
COMMIT = '5d491ebf2d052889cd207e1081ec0d31ee32f9c4'
RC1 = 'a1b74a944d64f9ba2e6dbe7ec08196066efd129944346ec5d1f7a7b3498940d4'
TABLE = 'fb782cf3b6819844cb00b213f74bf2ca7d408e372948c1cc65d11fcb840b0743'
NAME = 'lineage-24.0-UNOFFICIAL-gta8-SM-X205-DXJ5-B5-r3.zip'
BOARD = 'SRPUI28A005'
OLD = 'SRPUI28B006'
PART_BYTES = 67108864
RAW_BOOT = 34240512
BOOT_EXCEPT_BOARD = 'c71d7683e31ecf819fc41439a8c58449d2d3f1a22ed1d2e8921314fd20ea3cef'
PRIOR_SCRIPT = 'f4665dbc42198489de73cb9667df96d3f4625d2a053a81f9c187bbcbbf209aad'
PRIOR_ROOT = '1dcec214a5dcbdfd28c291b98c16d917848d8d86fedad21e7eb9e74bed0eefde'
DEVICE_MARK = 'ui_print("SM-X205 DXJ5 B5 r3 / recovery RC1");'
IMG_COMMANDS = {
    'ed195e0e880f74e8e4b528a9c82cbe0c1be41c0d58625adf4c73269843516568': 'recovery',
    'ea19463afb0d756cd7ec02e98c4731dbc021a64610641a2a1431b6418235a267': 'boot',
    '73ff5739977c20cf3d8c9d1279ed458162878cd4a529094f482f7ea33f879ca4': 'misc',
}


def verify_rc1(data):
    require(len(data) == PART_BYTES and sha(data) == RC1, 'Not the approved RC1 artifact')
    size, start = struct.unpack_from('<IQ', data, 1632)
    require(data[48:64].rstrip(b'\0').decode() == BOARD and (size, start) == (564970, 46948352)
            and sha(data[start:start+size]) == TABLE, 'RC1 is missing the DXJ5 table')
    return data[start:start+size]


def fetch(state):
    """Only this host-side step needs read access to the RC1 Actions artifact."""
    import recovery_inputs as inputs
    import recovery_only
    inputs.ci_dir()  # Validate the repository, manual event and branch.
    require(os.environ.get('STAGE') == 'image' and (state/'profile-dxj5').is_file(),
            'Expected DXJ5 image job')
    run = inputs.metadata(f'runs/{RUN}')
    a = inputs.metadata(f'artifacts/{ARTIFACT}')
    require(run['id'] == RUN and run['head_sha'] == COMMIT and run['head_branch'] == 'main'
            and run['repository']['full_name'] == inputs.REPO and run['conclusion'] == 'success'
            and run['path'] == '.github/workflows/gta8-recovery-dxj5.yml'
            and a['id'] == ARTIFACT and a['name'] == recovery_only.NAME and not a['expired']
            and a['size_in_bytes'] == PART_BYTES and a['digest'] == 'sha256:' + RC1
            and a['workflow_run']['id'] == RUN and a['workflow_run']['head_sha'] == COMMIT,
            'RC1 release is unavailable or mismatched')

    def read():
        with inputs.api(f'artifacts/{ARTIFACT}/zip') as reply:
            require(reply.url.startswith('https://'), 'Unexpected artifact URL')
            data = reply.read(PART_BYTES+1)
            if len(data) < PART_BYTES:
                raise OSError('Short RC1 download')
            return data

    data = inputs.retry(read)
    require(verify_rc1(data) == recovery_only.check_table(), 'RC1 differs from the public factory table')
    with (state/'r3-rc1.img').open('xb') as f:
        f.write(data)
    (state/'profile-r3').touch()
    print('Pinned RC1 artifact', ARTIFACT, 'from run', RUN, 'verified', RC1)


def project(data):
    """Change only reviewed image rules in the disposable, reduced Ninja manifest."""
    marker = ('--board ' + OLD).encode()
    rules = [line for line in data.splitlines() if marker in line]
    require(len(rules) == 3 and {sha(x) for x in rules} == set(IMG_COMMANDS),
            'Image rules changed since run 8')
    for line in rules:
        which = IMG_COMMANDS[sha(line)]
        board = ('--board ' + BOARD).encode()
        if which == 'recovery':
            board += b' --recovery_dtbo /mnt/work/dxj5/recovery_dtbo'
        data = data.replace(line, line.replace(marker, board))
    require(OLD.encode() not in data and data.count(BOARD.encode()) == 4, 'Unpatched board string')
    before = (b5.ZIP_ROOT+'/META/fastboot-info.txt ) && (').encode()
    after = b'( /usr/bin/python3 -I -B /mnt/work/dxj5/dxj5_avb.py build )'
    require(data.count(before) == data.count(after) == 1 and
            data.index(before) < data.index(b'/bin/make_recovery_patch ', data.index(before)) <
            data.index(b'add_img_to_target_files -a -v', data.index(before)) < data.index(after),
            'Unexpected packaging order')
    data = data.replace(before, before + b' /usr/bin/python3 -I -B /mnt/work/dxj5/r3.py stage ) && (')
    return data.replace(after, b'( /usr/bin/python3 -I -B /mnt/work/dxj5/r3.py check ) && ' + after)


def prepare(work, state):
    # The common B5 profile has already checked the original target_files command.
    target = work/'dxj5'
    manifest = work/'manifests/build-lineage_gta8.ninja'
    data = project(manifest.read_bytes())
    source = state/'r3-rc1.img'
    require(source.is_file() and not source.is_symlink(), 'RC1 input missing')
    table = verify_rc1(source.read_bytes())
    (target/'recovery_dtbo').write_bytes(table)
    shutil.copyfile(source, target/'rc1.img')
    shutil.copyfile(HERE/'r3.py', target/'r3.py')
    manifest.write_bytes(data)
    print('R3 selected for boot, recovery, vendor patch and signed OTA.', flush=True)


def stage(path, rc1):
    """Feed make_recovery_patch and add_img_to_target_files the very same inputs."""
    table = verify_rc1(rc1)
    misc = path/'META/misc_info.txt'
    lines = misc.read_text().splitlines()
    seen = set()
    for i, line in enumerate(lines):
        key, sep, value = line.partition('=')
        if not sep or key not in ('mkbootimg_args', 'recovery_mkbootimg_args', 'include_recovery_dtbo'):
            continue
        require(key not in seen, 'Ambiguous image arguments')
        seen.add(key)
        if key == 'include_recovery_dtbo':
            require(value in ('true', 'false'), 'Unexpected DTBO flag')
            lines[i] = 'include_recovery_dtbo=true'
        else:
            fields = value.split()
            require(fields.count('--board') == 1 and fields[fields.index('--board')+1] in (OLD, BOARD)
                    and '--recovery_dtbo' not in fields, 'Not the r2 mkbootimg profile')
            lines[i] = line.replace('--board ' + OLD, '--board ' + BOARD)
    require({'mkbootimg_args', 'recovery_mkbootimg_args'} <= seen and
            'board_uses_vendorimage=true' in lines and 'full_recovery_image=true' not in lines,
            'Expected separate vendor and patch-based recovery support')
    if 'include_recovery_dtbo' not in seen:
        lines.append('include_recovery_dtbo=true')
    misc.write_text('\n'.join(lines)+'\n')
    for folder in ('BOOTABLE_IMAGES', 'IMAGES', 'PREBUILT_IMAGES'):
        require(not any((path/folder/n).exists() for n in ('boot.img','recovery.img')),
                'Unexpected pre-existing image')
    (path/'BOOTABLE_IMAGES').mkdir(exist_ok=True)
    (path/'BOOTABLE_IMAGES/recovery.img').write_bytes(rc1)
    (path/'RECOVERY/recovery_dtbo').write_bytes(table)
    hook = path/'META/releasetools.py'
    text = hook.read_text()
    signature = 'def FullOTA_InstallBegin(info):\n'
    require(text.count(signature) == 1 and DEVICE_MARK not in text, 'Unexpected release hook')
    text = text.replace(signature, signature+'    info.script.AppendExtra('+repr(DEVICE_MARK)+')\n')
    compile(text, 'releasetools.py', 'exec')
    hook.write_text(text)
    print('R3 target files now use the DXJ5 boot name and the exact signed recovery RC1.', flush=True)


def check_boot(data):
    require(len(data) == PART_BYTES and data[:8] == b'ANDROID!' and
            data[48:64] == BOARD.encode().ljust(16,b'\0') and
            sha(data[:48]+data[64:RAW_BOOT]) == BOOT_EXCEPT_BOARD,
            'New boot does not preserve the r2 kernel, ramdisk, DTB, parameters and version')
    require(struct.unpack_from('<IQIIQ',data,1632) == (0,0,1660,163537,32505856),
            'Expected a v2 boot with external DTBO')
    require(data[-64:-60] == b'AVBf' and struct.unpack_from('>Q',data,len(data)-52)[0] == RAW_BOOT,
            'Boot AVB length mismatch')


def bounded_bzip(stream, limit):
    decoder = bz2.BZ2Decompressor()
    out = decoder.decompress(stream, max_length=limit+1)
    require(decoder.eof and not decoder.unused_data and len(out) <= limit, 'Bad recovery patch stream')
    return out


def signed_int(buf):
    # Standard BSDIFF40 lengths and seeks are little-endian sign/magnitude.
    value = int.from_bytes(buf, 'little')
    return -(value & ((1 << 63)-1)) if value >> 63 else value


def replay(boot, patch, recovery):
    """Validate the exact IMGDIFF2 single normal chunk used by this pair of images."""
    require(len(boot) == len(recovery) == PART_BYTES and 72 < len(patch) < PART_BYTES,
            'Wrong patch size')
    require(struct.unpack_from('<8sIIQQQ', patch) ==
            (b'IMGDIFF2', 1, 0, 0, PART_BYTES, 40) and patch[40:48] == b'BSDIFF40',
            'Unrecognized recovery patch format')
    a, b, size = struct.unpack_from('<QQQ', patch, 48)
    require(0 < a < len(patch) and 0 < b < len(patch) and 72+a+b < len(patch)
            and size == PART_BYTES, 'Patch range mismatch')
    control = bounded_bzip(patch[72:72+a], 4*1024*1024)
    diff = bounded_bzip(patch[72+a:72+a+b], size)
    extra = bounded_bzip(patch[72+a+b:], size)
    require(len(control)%24 == 0, 'Broken patch control records')
    src = dest = di = ei = 0
    for start in range(0,len(control),24):
        take, literal, skip = (signed_int(control[k:k+8]) for k in range(start,start+24,8))
        require(0 <= take <= len(diff)-di and 0 <= literal <= len(extra)-ei and
                dest+take+literal <= size, 'Patch control is out of bounds')
        delta = diff[di:di+take]
        if 0 <= src and src+take <= len(boot):
            old = boot[src:src+take]
            compared = old if not any(delta) else bytes((x+y)&255 for x,y in zip(old,delta))
        else:
            compared = bytes(((boot[src+i] if 0 <= src+i < len(boot) else 0)+x)&255
                             for i,x in enumerate(delta))
        require(compared == recovery[dest:dest+take] and
                extra[ei:ei+literal] == recovery[dest+take:dest+take+literal],
                'Vendor recovery patch did not reproduce the RC1 bytes')
        di += take
        ei += literal
        src += take + skip
        dest += take + literal
    require((dest,di,ei) == (size,len(diff),len(extra)), 'Incomplete patch replay')
    return len(control)//24


def verify_patch(boot, recovery, patch, script):
    # Compare the legacy SHA-1 fields written by Android's make_recovery_patch.
    src = hashlib.sha1(boot).hexdigest()
    dst = hashlib.sha1(recovery).hexdigest()
    fields = re.findall(r'EMMC:/dev/block/by-name/(boot|recovery)\$\(getprop ro\.boot\.slot_suffix\):(\d+):([a-f0-9]{40})',script)
    require(fields == [('recovery',str(PART_BYTES),dst),('boot',str(PART_BYTES),src),
                       ('recovery',str(PART_BYTES),dst)]
            and '--patch /vendor/recovery-from-boot.p' in script,
            'Stale recovery script hashes or unexpected patch path')
    count = replay(boot,patch,recovery)
    return dict(patch_sha256=sha(patch), boot_sha256=sha(boot), recovery_sha256=sha(recovery),
                script_sha256=sha(script.encode()), control_records=count, replay_verified=True)


def check(path):
    boot = (path/'IMAGES/boot.img').read_bytes()
    recovery = (path/'IMAGES/recovery.img').read_bytes()
    check_boot(boot)
    verify_rc1(recovery)
    require(sha((path/'BOOTABLE_IMAGES/recovery.img').read_bytes()) == RC1, 'Different RC1 source')
    proof = verify_patch(boot,recovery,(path/'VENDOR/recovery-from-boot.p').read_bytes(),
                         (path/'VENDOR/bin/install-recovery.sh').read_text())
    print(json.dumps(proof,sort_keys=True),flush=True)


def verify_zip(path):
    with zipfile.ZipFile(path) as z:
        names = z.namelist()
        require(len(names) == len(set(names)) == 25, 'Unexpected OTA entries')
        boot = z.read('boot.img')
        recovery = z.read('recovery.img')
        check_boot(boot)
        verify_rc1(recovery)
        script = z.read('META-INF/com/google/android/updater-script').decode()
        require(script.count(DEVICE_MARK) == 1 and
                sha(script.replace(DEVICE_MARK+'\n','').encode()) == PRIOR_SCRIPT,
                'Installer changed beyond the r3 identification message')
        require(sha(z.read('gta8_model.sh')) == '2332357e9cc295cfbd40751cc6649862933d9a8b19820f8fdadf992943460c6d'
                and sha(z.read('vbmeta.img')) != PRIOR_ROOT, 'Model check or signed root not refreshed')
        print(json.dumps(dict(r3=True,board=BOARD,boot_sha256=sha(boot),recovery_sha256=sha(recovery),
             rc1_artifact=ARTIFACT,installer_write_policy_unchanged=True),sort_keys=True))


def main():
    ap=argparse.ArgumentParser()
    ap.add_argument('operation', choices=['fetch','stage','check','verify'])
    ap.add_argument('--state',type=Path)
    ap.add_argument('--zip',type=Path)
    args=ap.parse_args()
    if args.operation=='fetch':
        fetch(args.state)
    elif args.operation=='verify':
        verify_zip(args.zip)
    else:
        require(sys.platform=='linux' and Path.cwd()==Path('/mnt/source')
                and os.environ.get('TARGET_PRODUCT')=='lineage_gta8', 'Expected the Android image rule')
        if args.operation=='stage':
            stage(Path(b5.ZIP_ROOT),(HERE/'rc1.img').read_bytes())
        else:
            check(Path(b5.ZIP_ROOT))


if __name__=='__main__':
    main()
