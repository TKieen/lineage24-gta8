# SPDX-License-Identifier: Apache-2.0
"""Change only the kernel executable in the verified previous r3c boot layout."""
import io
import json
import os
from pathlib import Path
import shutil
import zipfile

from boot_r3b import assemble
from check_volumes import CERT, UPDATER, download_artifact
from package_k414 import get_parts, package
from recovery_inputs import ci_dir, digest, fetch_tools, require
from recovery_only import CAPACITY, invoke, sha

KITS = {
    'K3': {
        'parent': 'K2', 'profile': 'k3-schedutil',
        'revision': 'ceb9549407140d0cfcc44cd490d23136c7447a8e',
        'base_boot': '70f075482a4b10dd9d67afbfa6d2a14033c926f3d7f823de72eb17486ba45d5d',
        'artifact': (18239268659, 52749073139, 50167354,
                     'f82a813dbcf76448a7699b7c48c335577bda75fcef2e209290b861c30c80b7c5'),
        'config_delta': {'CONFIG_CPU_FREQ_DEFAULT_GOV_WALT':['y',None],
                         'CONFIG_CPU_FREQ_DEFAULT_GOV_SCHEDUTIL':[None,'y']},
    },
    'K4': {
        'parent': 'K3', 'profile': 'k4-sustained',
        'revision': 'e87b36510d389ad9a5d36524887c2bc6ea71c42a',
        'base_boot': 'af6b56e16dcb460a128af4088cd36712125340559cf25d874e5b6da5a39bd43a',
        'artifact': (18242922361, 52756660864, 34077744,
                     '95e9f96e1f2526f67db9a326c8850465ce8675e8e5b4903ec93a3a4109495159'),
        'config_delta': {},
    },
}
BOARD = '938028ae8732c20dc7fbe4c61472bcb05b2bc09a1a69bef1c61fd636f3fd6bca'


def options(text):
    return {line.split('=', 1)[0]: line.split('=', 1)[1] for line in text.splitlines()
            if line.startswith('CONFIG_') and '=' in line}


def main():
    target = os.environ.get('TARGET', 'K3')
    spec = KITS[target]
    parent = spec['parent']
    restore = 'RESTORE-' + parent
    root = ci_dir()
    root.mkdir(mode=0o700)
    os.chdir(root)
    download_artifact(*spec['artifact'],Path('prior.zip'))
    rec = get_parts(int(os.environ['KERNEL_RUN']), target, profile=spec['profile'])
    os.environ.pop('GH_TOKEN', None)
    require(rec['commit'] == spec['revision'], 'Different kernel source')
    with zipfile.ZipFile('prior.zip') as kit:
        old = json.loads(kit.read('manifest.json'))[parent]
        require(old['boot'] == spec['base_boot'] and old['files']['ums512.dtb'] == rec['files']['ums512.dtb'],
                'Clock tables changed')
        before = options(kit.read(parent+'/kernel.config').decode())
        merged = kit.read(parent+'/merged.dtb')
        with zipfile.ZipFile(io.BytesIO(kit.read(old['file']))) as base:
            original = base.read('boot.img')
            cert = base.read(CERT)
            updater = base.read(UPDATER)
    require(sha(original) == spec['base_boot'] and sha(updater) ==
            '0510960df6cfb5b2bce75518ad5c35f39da07dc23727a7cd59ed8e2b976a20f7', 'Unexpected base')
    after = options(Path(target+'/kernel.config').read_text())
    changed = {n: [before.get(n),after.get(n)] for n in before.keys() | after.keys()
               if before.get(n) != after.get(n)}
    require(changed == spec['config_delta'], 'Unexpected config difference: '+str(changed))
    rec['config_changes'] = changed
    if target == 'K4':
        patch = Path(target+'/changes.patch').read_text()
        require('dxj5_a75_sample' in patch and 'dxj5_a75_request' in patch
                and 'dxj5_a75_until' in Path(target+'/System.map').read_text(), 'K4 code missing')
    image = Path(target+'/Image').read_bytes()
    require(image[56:60] == b'ARM\x64' and b'Linux version 4.14.199-perf+' in image
            and b'dxj5: GPU mux=4' in image and b'dxj5: A75 slot 5' in image,
            'Missing clock changes')
    fetch_tools(root)
    Path('old.img').write_bytes(original)
    parts = root/'parts'
    invoke(root,'unpack_bootimg.py','--boot_img',root/'old.img','--out',parts)
    require(digest(assemble(root,parts,'control')) == spec['base_boot'], 'Parent not reproducible')
    require(sha((parts/'dtb').read_bytes()[64:]) == BOARD,'DTB check')
    shutil.copyfile(target+'/Image', parts/'kernel')
    trial = assemble(root,parts,'trial')
    raw = trial.read_bytes()
    require(len(raw) == CAPACITY and raw[:8] == original[:8] and raw[12:576] == original[12:576]
            and raw[596:2048] == original[596:2048], 'Different boot layout')
    invoke(root,'unpack_bootimg.py','--boot_img',trial,'--out',root/'verify')
    for n in ('kernel','ramdisk','dtb'):
        require(digest(parts/n) == digest(root/'verify'/n), 'Unpacked component '+n)
    rec['packaged_dtb_sha256'] = BOARD
    records = {target:rec,restore:{}}
    paths = []
    for tag, boot, prior in [(restore,original,None),(target,raw,spec['base_boot'])]:
        ota = package(root,boot,tag,prior,updater,cert)
        records[tag].update(file=ota.name,boot=sha(boot),source=prior,zip_sha256=digest(ota))
        paths.append(ota)
    with zipfile.ZipFile('DXJ5-'+target+'.zip','x') as out:
        for q in paths:
            out.write(q, q.name)
        out.writestr('manifest.json',json.dumps(records,indent=2,sort_keys=True)+'\n')
        out.writestr(target+'/merged.dtb',merged,zipfile.ZIP_DEFLATED)
        for f in ['kernel.config','changes.patch','System.map']:
            out.write(target+'/'+f,target+'/'+f,zipfile.ZIP_DEFLATED)
    print(target, 'verified, parent board and ramdisk unchanged',sha(raw),changed)
    print('Kit SHA256',digest(Path('DXJ5-'+target+'.zip')))


if __name__ == '__main__':
    main()
