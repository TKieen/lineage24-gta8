# SPDX-License-Identifier: Apache-2.0
"""Pin the actual known-good K4 payload and pair it with the verified 5.4 lab boot."""
from pathlib import Path
from zipfile import ZipFile
import os, sys, hashlib, io, json, shutil, subprocess as sp
base=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(base/'b5'))
from check_volumes import CERT, UPDATER, download_artifact, sign
from recovery_inputs import REPO,digest,require
from recovery_only import CAPACITY,sha
from package_k414 import SCRIPT

K4='938340f79699dcc76f3ae1e1199b946c2a5691284371982017862ba37694e294'
K54='a6c281a5955c6b020143cd398252661fe40c995d1a4aa7b4861ebe72928b7c36'
NIK='d5eb8b193a23249651a56b42413f48e131388772083f0f306db6b3755c9df49a'
RC4='6226ae9542e165b93ffa0de06abf15f914359720a0d05d7d55320e888cdb5ae6'
out=Path('pair').resolve()
root=Path(os.environ['RUNNER_TEMP'])/'dxj5-trial'

def make(label, image, updater, cert, restoring):
    work=root/label
    work.mkdir()
    os.chdir(work)
    target=K4 if restoring else K54
    require(len(image)==CAPACITY and sha(image)==target,'boot size or digest')
    t=(base/'k414/verify.sh').read_text()
    t=t[:t.index('case "$root_hash" in')] + '[ "$root_hash" = '+NIK+' ] || fail_boot r3c_nik\n'+t[t.index('actual=$(sha256sum'):]
    if restoring:
        # A failed USB transfer might leave a partial boot. Restore to the
        # known K4 bytes only, never require an intact experimental kernel.
        gate='[ "$'+'{#actual}" = 64 ] || fail_boot unreadable_boot'
    else:
        gate='[ "$actual" = '+K4+' ] || fail_boot expected_K4'
        gate+='\n        '+'''
        r=/dev/block/by-name/recovery
        [ "$(readlink -f "$r")" = /dev/block/mmcblk0p41 ] || fail_boot recovery_map
        [ "$(blockdev --getsize64 "$r")" = 67108864 ] || fail_boot recovery_size
        hash=$(sha256sum "$r" | cut -c 1-64)
        [ "$(printf '%s' "$hash" | sha256sum | cut -c 1-64)" = ''' +RC4+' ] || fail_boot recovery_changed'
    verify=t.replace('@PREREQUISITE@',gate).replace('@TARGET@',target).replace('@NAME@',label).encode()
    script=(base/'k414/install.edify').read_text().replace('@NAME@',label).encode()
    sp.run(['sh','-n'],input=verify,check=True)
    require(script.count(b'/dev/block/')==1 and b'package_extract_file("boot.img", "/dev/block/by-name/boot")' in script,'write set')
    require(all(x not in script for x in (b'format(',b'reboot(',b'delete(')),'unexpected command')
    files={UPDATER:updater,SCRIPT:script,'boot.img':image,'verify.sh':verify,
           'META-INF/com/android/metadata':b'ota-type=BLOCK\npre-device=gta8\nota-required-cache=0\n'}
    sign(files,cert,label)
    package=work/(label+'-SM-X205-DXJ5.zip')
    shutil.copyfile(package,out/package.name)
    return dict(file=package.name,bytes=package.stat().st_size,sha256=digest(package),boot=target)

def main():
    require(os.environ['GITHUB_ACTIONS']=='true' and os.environ['GITHUB_REPOSITORY']==REPO and
            os.environ['GITHUB_REF']=='refs/heads/lab/kernel5-dxj5' and os.environ['GITHUB_EVENT_NAME']=='push','runner')
    out.mkdir()
    root.mkdir(mode=0o700)
    os.chdir(root)
    download_artifact(18254171539,52781995368,34079705,
        '19004f559c50e5dcb0681e98c3d82b5d9472ea9fda43679d1c29a57dc9b0ac8f',Path('k4.zip'))
    download_artifact(18415928896,53175739173,20390772,
        '1b1f6f2082d334446e93d299791c5a62bc7938efcbefa885e812ce7f762bdff0',Path('k54.zip'))
    os.environ.pop('GH_TOKEN',None)
    with ZipFile('k4.zip') as z, ZipFile(io.BytesIO(z.read('K4-SM-X205-DXJ5.zip'))) as old:
        prior,updater,cert=old.read('boot.img'),old.read(UPDATER),old.read(CERT)
    require(sha(updater)=='0510960df6cfb5b2bce75518ad5c35f39da07dc23727a7cd59ed8e2b976a20f7' and
            sha(cert)=='a4384ba815b9499a5ce349b4e33c1755278873fe2eac150a068823f526e6dbde','updater/OTA cert')
    with ZipFile('k54.zip') as z:
        lab=z.read('boot-5.4.254-DXJ5-LAB.img')
        data=json.loads(z.read('lab.json'))
    require(data['prior_boot']==K4 and data['sha256']==K54 and data['depmod_clean'] and
            not data['board']['overlap'] and data['module_count']==108,'lab proof')
    result={'RESTORE-K4':make('RESTORE-K4',prior,updater,cert,True),
            'K54':make('K54',lab,updater,cert,False)}
    (out/'pair.json').write_text(json.dumps(result,indent=2)+'\n')

if __name__=='__main__':
    main()
