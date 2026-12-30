# SPDX-License-Identifier: Apache-2.0
"""Change only the kernel executable in the verified r3c K2 boot layout."""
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

K2 = '70f075482a4b10dd9d67afbfa6d2a14033c926f3d7f823de72eb17486ba45d5d'
RELEASE = 'ceb9549407140d0cfcc44cd490d23136c7447a8e'


def options(text):
    return {line.split('=', 1)[0]: line.split('=', 1)[1] for line in text.splitlines()
            if line.startswith('CONFIG_') and '=' in line}


def main():
    root = ci_dir()
    root.mkdir(mode=0o700)
    os.chdir(root)
    download_artifact(18239268659, 52749073139, 50167354,
                      'f82a813dbcf76448a7699b7c48c335577bda75fcef2e209290b861c30c80b7c5',
                      Path('K2.zip'))
    rec = get_parts(int(os.environ['KERNEL_RUN']), 'K3', profile='k3-schedutil')
    os.environ.pop('GH_TOKEN', None)
    require(rec['commit'] == RELEASE, 'Different kernel source')
    with zipfile.ZipFile('K2.zip') as kit:
        old = json.loads(kit.read('manifest.json'))['K2']
        require(old['boot'] == K2 and old['files']['ums512.dtb'] == rec['files']['ums512.dtb'],
                'K2 clock tables changed')
        before = options(kit.read('K2/kernel.config').decode())
        merged = kit.read('K2/merged.dtb')
        with zipfile.ZipFile(io.BytesIO(kit.read(old['file']))) as base:
            original = base.read('boot.img')
            cert = base.read(CERT)
            updater = base.read(UPDATER)
    require(sha(original) == K2 and sha(updater) ==
            '0510960df6cfb5b2bce75518ad5c35f39da07dc23727a7cd59ed8e2b976a20f7', 'K2 base')
    after = options(Path('K3/kernel.config').read_text())
    changed = {n: [before.get(n),after.get(n)] for n in before.keys() | after.keys()
               if before.get(n) != after.get(n)}
    require(changed == {'CONFIG_CPU_FREQ_DEFAULT_GOV_WALT':['y',None],
                        'CONFIG_CPU_FREQ_DEFAULT_GOV_SCHEDUTIL':[None,'y']},
            'Unexpected config difference: '+str(changed))
    rec['config_changes'] = changed
    image = Path('K3/Image').read_bytes()
    require(image[56:60] == b'ARM\x64' and b'Linux version 4.14.199-perf+' in image
            and b'dxj5: GPU mux=4' in image and b'dxj5: A75 slot 5' in image,
            'Missing clock changes')
    fetch_tools(root)
    Path('old.img').write_bytes(original)
    parts = root/'parts'
    invoke(root,'unpack_bootimg.py','--boot_img',root/'old.img','--out',parts)
    require(digest(assemble(root,parts,'control')) == K2, 'K2 not reproducible')
    require(sha((parts/'dtb').read_bytes()[64:]) == old['packaged_dtb_sha256'],'DTB check')
    shutil.copyfile('K3/Image', parts/'kernel')
    trial = assemble(root,parts,'trial')
    raw = trial.read_bytes()
    require(len(raw) == CAPACITY and raw[:8] == original[:8] and raw[12:576] == original[12:576]
            and raw[596:2048] == original[596:2048], 'Different boot layout')
    invoke(root,'unpack_bootimg.py','--boot_img',trial,'--out',root/'verify')
    for n in ('kernel','ramdisk','dtb'):
        require(digest(parts/n) == digest(root/'verify'/n), 'Unpacked component '+n)
    records = {'K3':rec,'RESTORE-K2':{}}
    paths = []
    for tag, boot, prior in [('RESTORE-K2',original,None),('K3',raw,K2)]:
        ota = package(root,boot,tag,prior,updater,cert)
        records[tag].update(file=ota.name,boot=sha(boot),source=prior,zip_sha256=digest(ota))
        paths.append(ota)
    with zipfile.ZipFile('DXJ5-K3.zip','x') as out:
        for q in paths:
            out.write(q, q.name)
        out.writestr('manifest.json',json.dumps(records,indent=2,sort_keys=True)+'\n')
        out.writestr('K3/merged.dtb',merged,zipfile.ZIP_DEFLATED)
        for f in ['kernel.config','changes.patch','System.map']:
            out.write('K3/'+f,'K3/'+f,zipfile.ZIP_DEFLATED)
    print('K3 verified, K2 board and ramdisk unchanged',sha(raw),changed)
    print('Kit SHA256',digest(Path('DXJ5-K3.zip')))


if __name__ == '__main__':
    main()
