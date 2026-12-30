# SPDX-License-Identifier: Apache-2.0
"""Create boot-only SM-X205 DXJ5 trial packages and the exact r3b fallback."""
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import zipfile

from boot_r3b import assemble
from check_volumes import CERT, UPDATER, download_artifact, sign
from recovery_inputs import REPO, ci_dir, digest, fetch_tools, metadata, require
from recovery_only import check_table, invoke, sha, CAPACITY, DXJ5

HERE = Path(__file__).resolve().parents[1] / 'k414'
R3B = 'b46d8847275aaa3ec2afd4c8a8f72e04cb265fa4f013fbd364862adf04bf53e5'
SCRIPT = 'META-INF/com/google/android/updater-script'
PROFILES = {'K1': 'gpu950', 'K2': 'a75-2184-gpu950'}


def get_parts(run, label, *, profile=None):
    job = metadata(f'runs/{run}')
    require(job['repository']['full_name'] == REPO and job['event'] == 'workflow_dispatch'
            and job['head_branch'] == 'main' and job['conclusion'] == 'success'
            and job['path'] == '.github/workflows/gta8-k414.yml', 'Unexpected source run')
    items = metadata(f'runs/{run}/artifacts')['artifacts']
    item, = [x for x in items if x['name'] == 'k414.zip']
    require(item['workflow_run']['head_sha'] == job['head_sha']
            and 5000000 < item['size_in_bytes'] < 100000000, 'Input geometry')
    path = Path(label + '.zip')
    download_artifact(item['id'], run, item['size_in_bytes'], item['digest'].split(':')[1], path)
    with zipfile.ZipFile(path) as z:
        names = {'profile', 'kernel.config', 'Image', 'ums512.dtb', 'System.map', 'changes.patch'}
        require(set(z.namelist()) == names | {'checksums.sha256'} and len(z.namelist()) == 7
                and sum(i.file_size for i in z.infolist()) < 128*1024**2, 'Kernel parts')
        checks = {k:v for v,k in (l.split() for l in z.read('checksums.sha256').decode().splitlines())}
        require(set(checks) == names and all(sha(z.read(k)) == checks[k] for k in names), 'Hashes')
        expected = profile or PROFILES[label]
        require(z.read('profile').decode().strip() == expected, 'Kernel profile')
        folder = Path(label)
        folder.mkdir()
        for name in names:
            (folder/name).write_bytes(z.read(name))
    return dict(run=run, commit=job['head_sha'], artifact=item['id'],
                digest=digest(path), profile=expected, files=checks)


def values(dtb, name, prop):
    data = subprocess.check_output(['fdtget', '-t', 'u', str(dtb), name, prop], text=True)
    return list(map(int, data.split()))


THERMAL = [('/thermal-zones/soc-thmzone', 'sustainable-power', 3000),
           ('/thermal-zones/soc-thmzone/trips/trip-point@0', 'temperature', 70000),
           ('/thermal-zones/soc-thmzone/trips/trip-point@1', 'temperature', 85000)]
ESCROW = '/reserved-memory/rebootescrow@fff70000'


def board_fixups(new, old):
    # Keep the larger kernel's new reserved area and align its consumer, which
    # upstream still points into the old 0x81ff0000 region.
    def write(node, prop, cells):
        subprocess.run(['fdtput', '-t', 'x', new, node, prop,
                        *(format(n, 'x') for n in cells)], check=True)
    reserve = values(new, ESCROW, 'reg')
    require(reserve == [0,0xfff70000,0,65536] and
            values(new,'/rebootescrow@0','reg') == [0,0x81ff0000,0,65536], 'Unrecognized escrow')
    write('/rebootescrow@0','reg',reserve)
    for node, prop, expected in THERMAL:
        require(values(old,node,prop) == [expected], 'Unknown stock thermal policy')
        write(node,prop,[expected])


def validate_dt(new, old, label):
    require(values(new, ESCROW, 'reg') == values(new,'/rebootescrow@0','reg') ==
            [0,0xfff70000,0,65536], 'Escrow mismatch')
    require(values(new,'/reserved-memory/ramoops@fff80000','reg') ==
            [0,0xfff80000,0,262144], 'RC4 pstore location changed')
    for node, prop, expected in THERMAL:
        require(values(new,node,prop) == [expected], 'Thermal policy changed')
    is_k2 = label == 'K2'
    big = '/soc/aon/cpudvfs-dev@322a8000/big-core-cluster'
    for node in ('clus0','clus1','scu','periph','gic','atb'):
        require(values(new, '/cpufreq-'+node, 'sprd,cpufreq-temp-threshold') == [65], 'Temperature')
    for suffix in ('','-1','-2','-1-65','-2-65'):
        for n in (0,1):
            node = '/cpufreq-clus' + str(n)
            prop = 'operating-points-T618' + suffix
            want = values(old, node, prop)
            if is_k2 and n == 1 and suffix in ('-1','-2'):
                require(want[0] == 2002000, 'Stock A75 table')
                want[0] = 2184000
            require(values(new, node, prop) == want, 'Clock or voltage mismatch: ' + node + prop)
        prop = 'big-core-dvfs-tbl-T618' + suffix
        row = values(old, big, prop)
        if is_k2 and suffix in ('-1','-2'):
            require(row[-1] == 4, 'Unexpected stock PLL slot')
            row[-1] = 5
        require(values(new, big, prop) == row, 'Hardware row mismatch')
    gpu = '/soc/mm/gpu@60000000'
    opp = values(new,gpu,'operating-points')
    require(opp == values(old,gpu,'operating-points') + [900000,800000,950000,800000],
            'Expected 900 and 950 MHz only')
    require(values(new,gpu,'sprd,dvfs-lists')[-12:] ==
            [850000,800000,8,1,900000,800000,8,1,950000,800000,8,1], 'GPU GPLL mapping')
    require(values(new,gpu,'sprd,dvfs-range-max') == [6], 'GPU maximum')


def build_image(root, label, old, overlay, original):
    d = root/label
    cfg = set((d/'kernel.config').read_text().splitlines())
    required = ('CPU_FREQ_DEFAULT_GOV_WALT','SCHED_WALT','SPRD_THERMAL','THERMAL',
                'SPRD_GPU_COOLING_DEVICE','SPRD_CPU_COOLING_DEVICE','ARM_SPRD_HW_CPUFREQ_NORMAL',
                'SECURITY_SELINUX','LRU_GEN','ZRAM','IKCONFIG')
    require(all('CONFIG_'+n+'=y' in cfg for n in required) and
            not any(re.match(r'CONFIG_(KSU|SUSFS|NOMOUNT).*=[ym]', s) for s in cfg), 'Config mismatch')
    image = (d/'Image').read_bytes()
    require(image[56:60] == b'ARM\x64' and b'Linux version 4.14.199-perf+' in image
            and b'dxj5: GPU mux=4' in image and (b'dxj5: A75 slot 5' in image) == (label == 'K2'),
            'Wrong kernel build')
    new = d/'ums512.dtb'
    board_fixups(new, old)
    validate_dt(new, old, label)
    merged = d/'merged.dtb'
    subprocess.run(['fdtoverlay', '-i', new, '-o', merged, overlay], check=True)
    validate_dt(merged, old, label)
    inputs = d/'parts'
    inputs.mkdir()
    shutil.copyfile(d/'Image', inputs/'kernel')
    shutil.copyfile(root/'base/ramdisk', inputs/'ramdisk')
    data = new.read_bytes()
    require(struct.unpack_from('>II', data) == (0xd00dfeed, len(data)), 'FDT header')
    table = struct.pack('>16I',0xd7b7ab1e,64+len(data),32,32,1,32,2048,0,len(data),64,0,0,0,0,0,0)
    (inputs/'dtb').write_bytes(table + data)
    result = assemble(root, inputs, label+'-signed')
    raw = result.read_bytes()
    require(len(raw) == CAPACITY and raw[:8] == original[:8] and raw[12:576] == original[12:576]
            and raw[596:1648] == original[596:1648] and raw[1652:2048] == original[1652:2048],
            'Layout mismatch')
    require(raw[48:64].rstrip(b'\0').decode() == DXJ5, 'Unexpected board')
    invoke(root, 'unpack_bootimg.py','--boot_img',result,'--out',d/'unpacked')
    for n in ('kernel','ramdisk','dtb'):
        require(digest(d/'unpacked'/n) == digest(inputs/n), n+' mismatched')
    print(label, 'verified 25C10 overlay, voltage and frequency tables, AVB boot',sha(raw),flush=True)
    return raw

def package(root, image, label, previous, updater, cert):
    work = root/('zip-'+label)
    work.mkdir()
    os.chdir(work)
    if previous:
        gate = '[ "$actual" = '+previous+' ] || fail_boot wrong_input'
    else:
        # Recovery of a partial boot write is intentional on the paired RC4 + r3c device.
        gate = '[ "${#actual}" = 64 ] || fail_boot unreadable_boot'
    verify = (HERE/'verify.sh').read_text().replace('@NAME@',label).replace('@TARGET@',sha(image))
    verify = verify.replace('@PREREQUISITE@',gate).encode()
    subprocess.run(['sh','-n'],input=verify,check=True)
    script = (HERE/'install.edify').read_text().replace('@NAME@',label).encode()
    require(script.count(b'/dev/block/by-name/') == 1 and b'/dev/block/by-name/boot' in script
            and b'format(' not in script and b'reboot(' not in script, 'Unexpected updater target')
    files = {UPDATER: updater, SCRIPT: script, 'boot.img': image, 'verify.sh': verify,
             'META-INF/com/android/metadata': b'ota-type=BLOCK\npre-device=gta8\nota-required-cache=0\n'}
    sign(files,cert,label)
    ota = work/(label + '-SM-X205-DXJ5.zip')
    os.chdir(root)
    return ota


def main():
    root = ci_dir()
    root.mkdir(mode=0o700)
    os.chdir(root)
    download_artifact(18227803065,52721529424,14991526,
                      '351fa6cd7533dff5a9f2a94cfd4c969dd85012449491a4436e68341814277cbf',
                      Path('boot-r3b.zip'))
    records = {'K1':get_parts(int(os.environ['GPU_RUN']), 'K1'),
               'K2':get_parts(int(os.environ['CPU_RUN']), 'K2')}
    require(records['K1']['commit'] == records['K2']['commit'], 'Build revisions differ')
    os.environ.pop('GH_TOKEN', None)
    fetch_tools(root)
    with zipfile.ZipFile('boot-r3b.zip') as base:
        original = base.read('boot.img')
        cert = base.read(CERT)
        updater = base.read(UPDATER)
    require(sha(original) == R3B and sha(updater) ==
            '0510960df6cfb5b2bce75518ad5c35f39da07dc23727a7cd59ed8e2b976a20f7', 'Wrong base')
    Path('old.img').write_bytes(original)
    invoke(root,'unpack_bootimg.py','--boot_img',root/'old.img','--out',root/'base')
    require(digest(assemble(root,root/'base','control')) == R3B, 'r3b reconstruction')
    old = root/'original.dtb'
    old.write_bytes((root/'base/dtb').read_bytes()[64:])
    table = check_table()
    size, start, board = struct.unpack_from('>3I',table,32+2*32)
    require(board == 0x1100 and size == 165546, 'Expected DXJ5 25C10')
    overlay = root/'25c10.dtbo'
    overlay.write_bytes(table[start:start+size])
    results = []
    previous = None
    records['RESTORE-r3b'] = {}
    for label in ['RESTORE-r3b','K1','K2']:
        raw = original if not previous else build_image(root, label, old, overlay, original)
        if previous:
            records[label]['packaged_dtb_sha256'] = digest(root/label/'ums512.dtb')
        ota = package(root, raw, label, previous, updater, cert)
        records[label].update(source=previous, boot=sha(raw), file=ota.name, zip_sha256=digest(ota))
        results.append(ota)
        previous = sha(raw)
    probe = root.parent/'cpu-ticks'
    records['cpu-ticks'] = digest(probe)
    manifest = root/'manifest.json'
    manifest.write_text(json.dumps(records,indent=2)+'\n')
    with zipfile.ZipFile('DXJ5-k414.zip','x',zipfile.ZIP_STORED) as z:
        for path in results+[manifest,probe]:
            z.write(path,path.name)
        for label in PROFILES:
            for part in ('kernel.config','changes.patch','System.map','merged.dtb'):
                z.write(root/label/part,label+'/'+part,zipfile.ZIP_DEFLATED)
    print('RC4 lab kit',digest(Path('DXJ5-k414.zip')))


if __name__ == '__main__':
    main()
