# SPDX-License-Identifier: Apache-2.0
"""Make a laboratory boot image only, using a complete pinned Linux build."""
from pathlib import Path
from zipfile import ZipFile
import gzip, io, json, os, shutil, struct, subprocess as sp, sys, tarfile
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent/'b5'))
from check_volumes import download_artifact
from boot_r3b import assemble, parse_cpio, encode_cpio
from recovery_inputs import metadata, digest, REPO, require, fetch_public_tools
from recovery_only import invoke, sha, CAPACITY

root = Path(os.environ['RUNNER_TEMP'])/'k54-boot'
output = Path('lab-boot').resolve()
K4 = '938340f79699dcc76f3ae1e1199b946c2a5691284371982017862ba37694e294'
K4_RAMDISK = 'e3d430ad675fb2bcf2375fe81705ef9280388bfeaa1598b8ce8601f9ad0c1a4c'


def fetch():
    pin = json.loads((HERE/'inputs.json').read_text())
    job = metadata('runs/'+str(pin['run']))
    require(job['conclusion']=='success' and job['head_sha']==pin['commit'] and
            job['path']=='.github/workflows/gta8-k54.yml' and job['head_branch']=='lab/kernel5-dxj5'
            and job['repository']['full_name']==REPO, 'Unexpected kernel job')
    download_artifact(pin['artifact'],pin['run'],pin['bytes'],pin['digest'],Path('parts.zip'))
    download_artifact(18254171539,52781995368,34079705,
        '19004f559c50e5dcb0681e98c3d82b5d9472ea9fda43679d1c29a57dc9b0ac8f',Path('prior.zip'))
    os.environ.pop('GH_TOKEN',None)
    with ZipFile('prior.zip') as z, ZipFile(io.BytesIO(z.read('K4-SM-X205-DXJ5.zip'))) as inner:
        parent=inner.read('boot.img')
    require(sha(parent)==K4,'Prior boot mismatch')
    Path('prior.img').write_bytes(parent)
    parts = {'Image','System.map','Module.symvers','kernel.config','board.json','ums512.dtb','modules.tar.gz'}
    with ZipFile('parts.zip') as z:
        assert set(z.namelist())==parts|{'SHA256SUMS'}
        checks={name:h for h,name in (l.split() for l in z.read('SHA256SUMS').decode().splitlines())}
        assert checks.keys()==parts
        for name,h in checks.items():
            data=z.read(name)
            require(sha(data)==h, name)
            Path(name).write_bytes(data)
    return pin


def modules(entries):
    with tarfile.open('modules.tar.gz') as tar:
        tar.extractall('tree',filter='data')
    directory, = Path('tree/lib/modules').iterdir()
    release=directory.name
    assert release.startswith('5.4.254') and 'gta8-dxj5-lab' in release
    ko={p.name:p for p in directory.rglob('*.ko')}
    assert len(ko)==len(list(directory.rglob('*.ko')))
    required={'sprd_camera.ko','sprd_sensor.ko','mmdvfs.ko','sprd_cpp.ko','sprd_vdsp.ko',
              'wcn_bsp.ko','sprd_wlan.ko','sc2355_sdio_wlan.ko','sprdbt_tty.ko','sprd_fm.ko',
              'snd-soc-sprd-card.ko','snd-soc-sprd-codec-sc2730.ko','vsp.ko','jpg.ko'}
    print('Built modules:',sorted(ko),flush=True)
    require(required.issubset(ko),str(required-ko.keys()))
    scratch=Path('flat/lib/modules')/release
    scratch.mkdir(parents=True)
    for name,path in ko.items():
        assert sp.check_output(['modinfo','-F','vermagic',path],text=True).split()[0]==release
        shutil.copyfile(path,scratch/name)
    paths=(directory/'modules.order').read_text().splitlines()
    order=[Path(x).name for x in paths]
    assert set(order)==ko.keys() and len(order)==len(ko)
    (scratch/'modules.order').write_text('\n'.join(order)+'\n')
    for file in ('modules.builtin','modules.builtin.modinfo'):
        shutil.copyfile(directory/file,scratch/file)
    proc=sp.run(['depmod','-b','flat','-e','-F','System.map',release],capture_output=True,text=True,check=True)
    print(proc.stderr[:2500])
    require(not proc.stderr.strip(),'depmod diagnostics, check the symbol table and module metadata')
    # Never request donor factory/debug or alternative chipset modules at boot.
    exclude=('/autotest/','sprd_lookat','djtag','busmonitor','sc2332','fan54015','sprd_iq',
             '/debug/','testmode','usbnet','asix','ax88179','mipi_log','slog_bridge',
             'iptable_ipsec_dump','sprd_mipi.ko','mipi_driver.ko','nq-nci.ko','cpufreq_userspace.ko')
    load=[Path(p).name for p in paths if not any(x in p for x in exclude)]
    assert required.issubset(load)
    assert not {'gpio.ko','pinctrl.ko','core.ko','sprd_lookat.ko'}.intersection(load)
    deps={line.split(':')[0]:line.split(':')[1].split() for line in (scratch/'modules.dep').read_text().splitlines()}
    assert deps.keys()==ko.keys()
    for name in load:
        assert set(deps[name]).issubset(load),(name,deps[name])
    for folder in ('lib','lib/modules'):
        entries[folder]=(0o40755,b'')
    for name in sorted(ko.keys()|{'modules.dep','modules.alias','modules.softdep'}):
        entries['lib/modules/'+name]=(0o100644,(scratch/name).read_bytes())
    entries['lib/modules/modules.load']=(0o100644,('\n'.join(load)+'\n').encode())
    return dict(release=release,module_count=len(ko),load=load,excluded=sorted(ko.keys()-set(load)),
                depmod_clean=True,dependency_closure_verified=True)


def main():
    require(os.environ['GITHUB_REPOSITORY']==REPO and os.environ['GITHUB_REF']=='refs/heads/lab/kernel5-dxj5'
            and os.environ['GITHUB_EVENT_NAME']=='push' and os.environ['GITHUB_ACTIONS']=='true','Hosted lab only')
    root.mkdir(mode=0o700)
    os.chdir(root)
    pin=fetch()
    fetch_public_tools(root)
    invoke(root,'unpack_bootimg.py','--boot_img',root/'prior.img','--out',root/'base')
    ramdisk=Path('base/ramdisk').read_bytes()
    require(sha(ramdisk)==K4_RAMDISK,'Ramdisk changed')
    data=parse_cpio(gzip.decompress(ramdisk))
    original=data.copy()
    meta=modules(data)
    board=json.loads(Path('board.json').read_text())
    assert board['applied'] and not board['missing'] and not board['overlap']
    assert board['sha256']==digest(Path('ums512.dtb'))
    image=Path('Image').read_bytes()
    assert image[56:60]==b'ARM\x64' and ('Linux version '+meta['release']).encode() in image
    assert b'dxj5: A75 slot 5' in image and b'dxj5: GPU mux=4' in image
    cfg=set(Path('kernel.config').read_text().splitlines())
    for name in ('ARM_SPRD_GTA8_CPUFREQ MMC_SDHCI_SPRD ARM64_4K_PAGES CPU_THERMAL SECURITY_SELINUX '
                 'SPRD_THERMAL SPRD_THERMAL_MAX_FREQ_LIMIT SPRD_GPU_COOLING_DEVICE SPRD_CPU_COOLING '
                 'CHARGER_MANAGER TARGET_UMS512_1H10 FUEL_GAUGE_SC27XX TRUSTY DM_VERITY DM_DEFAULT_KEY FS_ENCRYPTION '
                 'F2FS_FS EXT4_FS ANDROID_BINDER_IPC TOUCHSCREEN_HIMAX_IC_HX83102 DRM_SPRD_DSI '
                 'DRM_SPRD_DPU0 SPRD_SIPC SPRD_UMS512_CLK ZRAM').split():
        require('CONFIG_'+name+'=y' in cfg,name)
    dt=Path('ums512.dtb').read_bytes()
    assert board['jeita_tables_checked']==24 and len(board['enabled'])==31
    assert b'sgm4154x_charger' in image and b'samsung,dxj5-sgm4154x' in dt
    table=struct.pack('>16I',0xd7b7ab1e,64+len(dt),32,32,1,32,2048,0,len(dt),64,0,0,0,0,0,0)
    parts=root/'parts'
    parts.mkdir()
    (parts/'kernel').write_bytes(image)
    (parts/'dtb').write_bytes(table+dt)
    (parts/'ramdisk').write_bytes(gzip.compress(encode_cpio(data),compresslevel=9,mtime=0))
    result=assemble(root,parts,'signed')
    assert result.stat().st_size==CAPACITY
    invoke(root,'unpack_bootimg.py','--boot_img',result,'--out',root/'extracted')
    for name in ['kernel','ramdisk','dtb']:
        assert digest(root/'extracted'/name)==digest(parts/name)
    recovered=parse_cpio(gzip.decompress((root/'extracted/ramdisk').read_bytes()))
    assert recovered==data and all(recovered[n]==v for n,v in original.items())
    meta.update(source=pin,prior_boot=K4,sha256=digest(result),board=board,verified_avb_test_key=True,
                image_sha256=sha(image),tested_on_device=False,ready_for_install=False)
    output.mkdir()
    shutil.copyfile(result,output/'boot-5.4.254-DXJ5-LAB.img')
    shutil.copyfile('kernel.config',output/'kernel.config')
    (output/'lab.json').write_text(json.dumps(meta,indent=2)+'\n')
    print('Offline boot only',meta['sha256'],meta['release'],meta['module_count'])


if __name__=='__main__':
    main()
