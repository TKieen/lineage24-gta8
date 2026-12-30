# SPDX-License-Identifier: Apache-2.0
"""Prepare paired, signed product diagnostics and rollback images from r3 artifacts."""
from pathlib import Path
import base64
import concurrent.futures
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import zipfile
import brotli

from check_volumes import HERE, UPDATER, r3_inputs, download_artifact, sign
from recovery_inputs import ci_dir, digest, fetch_tools, require, public_input, AVB_ROOT, KEY_NAME
from recovery_only import invoke
from dxj5_avb import sha, load_tool, inspect_root, image_meta, factory, DYNAMIC, SLOTS

BLOCK = 4096
SIZE = 2120019968
EXT = 2086486016
BASE_PRODUCT = 'ab7c4028917506574ddf4fdb0830583fc0dd475e429e2853761cd04a9f7ae654'
BASE_VBMETA = '390ba96a5c38bdec54dea43ed3ddb927b32ef6ba40172745e54654a6ba75b378'
SIZES = {'system':1803411456, 'product':SIZE, 'system_ext':989319168, 'vendor':1032085504}
HASHES = {'system':'da4a09165bd52ca6d7f21eb2b2ed6bb2248b270a921c7ae197e688454157123b',
          'product':BASE_PRODUCT,
          'system_ext':'173059a959e0cd6c7bd973c5c1120418695860479e38c8c07aa60c4f5a6b7f77',
          'vendor':'4d5b63c20a1b5a5f2aff62fb6975276d84775456ed5fc1d32d52f3a4e7d71e34'}


def unfold(part, *, upstream=False):
    require(not upstream or part=='product','Expected upstream product only')
    out = Path('upstream-product.img' if upstream else part+'.img')
    length = 2061406208 if upstream else SIZES[part]
    with zipfile.ZipFile('upstream.zip' if upstream else 'r3.zip') as z, out.open('xb') as f:
        lines = z.read(part+'.transfer.list').decode().splitlines()
        require(lines[:1]==['4'] and lines[2:4]==['0','0'], 'Unknown block format')
        decoder = brotli.Decompressor()
        pending = b''
        with z.open(part+'.new.dat.br') as body:
            for cmd in lines[4:]:
                op, spec = cmd.split()
                require(op in ('new','zero','erase'), 'Unexpected op')
                if op != 'new':
                    continue
                v = [int(x) for x in spec.split(',')]
                for a, b in zip(v[1::2],v[2::2]):
                    require(f.tell()<=a*BLOCK<b*BLOCK<=length, 'Unexpected range')
                    f.seek(a*BLOCK)
                    n=(b-a)*BLOCK
                    while n:
                        while not pending:
                            chunk=body.read(65536)
                            require(chunk, 'Truncated data')
                            pending=decoder.process(chunk)
                        take=min(n,len(pending))
                        f.write(pending[:take])
                        pending=pending[take:]
                        n-=take
            require(not pending and decoder.is_finished() and not body.read(1), 'Trailing bytes')
        f.truncate(length)
    if not upstream:
        require(digest(out)==HASHES[part], 'Unverified '+part)
        print('Verified full r3',part,flush=True)


def command(*args):
    return subprocess.check_output([str(a) for a in args],stderr=subprocess.STDOUT)


def prepare_product(root, public=None, *, webview=False):
    target = Path('product.img')
    source = Path('original-product.img')
    target.rename(source)
    with target.open('xb') as out, source.open('rb') as src:
        left=EXT
        while left:
            part=src.read(min(left,2**22))
            require(part, 'Truncated ext4')
            out.write(part)
            left-=len(part)
    key='testkey_rsa2048.pem'
    data=public_input(AVB_ROOT+'test/data/'+key)
    require(len(data)==1675 and hashlib.sha1(b'blob 1675\0'+data).hexdigest() ==
            '867dcff54fcae594321503ec02978929bae1542f', 'Unexpected public AOSP development fixture')
    Path(key).write_bytes(data)
    if webview:
        require(public is None, 'No host key in release')
        command('debugfs','-R','dump /app/webview/webview.apk old-provider.apk',target)
        require(digest(Path('old-provider.apk')) ==
                '4bdd2fd79e04443356deb464a4bcb4a2b599ed6ac56dbf565e737a23ade01c10',
                'Unexpected installed provider')
        cmd=['rm /app/webview/oat/arm64/webview.odex','rm /app/webview/oat/arm64/webview.vdex',
             'rm /app/webview/webview.apk']
        items=(('/app/webview/webview.apk','webview.apk','system_file'),)
    else:
        require(public is not None, 'Missing public ADB authorization')
        config=(HERE/'boot-report.rc').read_bytes()
        Path('probe.rc').write_bytes(config)
        Path('pc-public').write_bytes(public+b' dxj5-usb\n')
        cmd=['mkdir /etc/security']
        items=(('/etc/security',None,'system_file'),
               ('/etc/security/adb_keys','pc-public','adb_keys_file'),
               ('/etc/init/zz-gta8-boot-report.rc','probe.rc','system_file'))
    for idx,(path,fn,label) in enumerate(items):
        mode='0100644' if fn else '040755'
        if fn:
            cmd.append(f'write {fn} {path}')
        context=f'label-{idx}'
        Path(context).write_bytes(f'u:object_r:{label}:s0'.encode()+b'\0')
        cmd.extend([f'sif {path} mode {mode}',f'sif {path} uid 0',f'sif {path} gid 0',
                    f'ea_set -f {context} {path} security.selinux'])
    Path('update.commands').write_text('\n'.join(cmd)+'\n')
    result=command('debugfs','-w','-f','update.commands',target)
    require(b'File not found' not in result and b'Usage:' not in result, 'Unexpected debugfs response')
    for idx,(path,fn,label) in enumerate(items):
        command('debugfs','-R',f'ea_get -f label-read-{idx} {path} security.selinux',target)
        require(Path(f'label-read-{idx}').read_bytes()==Path(f'label-{idx}').read_bytes(), 'SELinux label')
        if fn:
            command('debugfs','-R',f'dump {path} {fn}.check',target)
            require(Path(fn).read_bytes()==Path(fn+'.check').read_bytes(),'File mismatch')
    subprocess.run(['e2fsck','-fn',str(target)],check=True)
    invoke(root,'avbtool.py','add_hashtree_footer','--image',target,'--partition_name','product',
           '--partition_size',SIZE,'--algorithm','SHA256_RSA2048','--key',key,
           '--salt',sha(b''),'--prop','com.android.build.product.os_version:17',
           '--prop','com.android.build.product.fingerprint:',
           '--prop','com.android.build.product.security_patch:2026-11-01','--rollback_index',0)
    require(target.stat().st_size==SIZE,'Product geometry changed')
    invoke(root,'avbtool.py','verify_image','--image',target,'--key',key)
    print('Signed product verified with original partition capacity and FEC',flush=True)


def sign_root(root, tool, original):
    _, previous, before = inspect_root(tool, original)
    stock_key,_ = factory(tool)
    Path('oem.avbpubkey').write_bytes(stock_key)
    chains=[name+':'+str(slot)+':'+('r2.avbpubkey' if name=='boot' else 'oem.avbpubkey')
            for name,slot in SLOTS.items()]
    args=['make_vbmeta_image','--output','vbmeta.img','--algorithm','SHA256_RSA4096',
          '--key',KEY_NAME,'--padding_size','4096']
    for name in DYNAMIC:
        args.extend(['--include_descriptors_from_image',name+'.img'])
    for chain in chains:
        args.extend(['--chain_partition',chain])
    invoke(root,'avbtool.py',*args)
    new=Path('vbmeta.img').read_bytes()
    _, current, after = inspect_root(tool,new)
    require(len(new)==len(original)==12288 and {k for k in after if before[k]!=after[k]}=={'product'},
            'Unexpected verified boot dependency change')
    require(after['product']==image_meta(tool,Path('product.img'),'product')[2], 'Product chain')
    for desc in current:
        if isinstance(desc,tool.AvbHashtreeDescriptor) and desc.partition_name=='product':
            require(desc.fec_num_roots==2 and desc.fec_size>0 and desc.image_size==EXT,
                    'Unexpected protection profile')
    tool.Avb().verify_image(str(root/'vbmeta.img'),None,chains,False,False)
    print('Verified all four images and original boot and OEM key assignments',flush=True)
    return new


def differences(first, second, limit_mib=64):
    spans=[]
    forward=bytearray()
    reverse=bytearray()
    with first.open('rb') as a, second.open('rb') as b:
        for i in range(SIZE//BLOCK):
            x=a.read(BLOCK)
            y=b.read(BLOCK)
            require(len(x)==len(y)==BLOCK,'Short block')
            if x==y:
                continue
            if spans and spans[-1][1]==i and i-spans[-1][0]<1024:
                spans[-1][1]=i+1
            else:
                spans.append([i,i+1])
            reverse.extend(x)
            forward.extend(y)
    require(0<len(forward)==len(reverse)<=limit_mib*1024**2, 'Unexpected product delta')
    commands=['4',str(len(forward)//BLOCK),'0','0']
    for a,b in spans:
        commands.append('new 2,%d,%d' % (a,b))
    print('Changed product blocks',len(forward)//BLOCK,'spans',len(spans),flush=True)
    return ('\n'.join(commands)+'\n').encode(),bytes(forward),bytes(reverse)


def package(root,updater,cert,action,source,target,oldvb,newvb,ops,delta):
    folder = root/action
    folder.mkdir(mode=0o700)
    script=(HERE/'probe.edify').read_bytes().replace(b'@ACTION@',action.encode())
    check=(HERE/'verify-pair.sh').read_text()
    for name,val in (('OLDROOT',sha(oldvb)),('NEWROOT',sha(newvb)),
                     ('OLDPRODUCT',source),('NEWPRODUCT',target)):
        require(check.count('@'+name+'@')==1,'Missing digest token')
        check=check.replace('@'+name+'@',val)
    files = {UPDATER:updater,'META-INF/com/google/android/updater-script':script,
             'META-INF/com/android/metadata':b'ota-type=BLOCK\npre-device=gta8\nota-required-cache=0\n',
             'product.new.dat.br':brotli.compress(delta,quality=3),'product.patch.dat':b'',
             'product.transfer.list':ops,'vbmeta.img':newvb,'verify-pair.sh':check.encode()}
    os.chdir(folder)
    try:
        sign(files,cert,action)
    finally:
        os.chdir(root)
    return folder/(action+'-SM-X205-DXJ5.zip')


def inputs_for_build():
    os.umask(0o077)
    inputs=json.loads(os.environ.pop('GTA8_DIAGNOSTIC_INPUT'))
    public=inputs['adb_public'].encode('ascii')
    password=inputs['transport']
    require(len(public)==700 and len(base64.b64decode(public,validate=True))==524
            and re.fullmatch('[a-f0-9]{64}',password),'Invalid delivery input')
    root=ci_dir()
    root.mkdir(mode=0o700)
    os.chdir(root)
    updater,cert=r3_inputs()
    download_artifact(18230393706,52727846994,3532834,
                      '6c52a2174d7a175998577be8032228c12b618ccaffeb96eba1fa7e59799f266a',
                      Path('gta8-fec.tar.zst'))
    os.environ.pop('GH_TOKEN',None)
    helpers=root/'fec-bin'
    helpers.mkdir(mode=0o700)
    members=command('tar','--zstd','-tf','gta8-fec.tar.zst').decode().splitlines()
    require(all(m=='./' or re.fullmatch(r'\./(fec|[a-zA-Z0-9_+.-]+\.so)',m) for m in members),
            'Unexpected host archive paths')
    command('tar','--zstd','--no-same-owner','-xf','gta8-fec.tar.zst','-C',helpers)
    os.environ['PATH']=str(helpers)+os.pathsep+os.environ['PATH']
    # Restrict build-8 shared libraries to the standalone FEC command.
    (helpers/'fec').rename(helpers/'fec-real')
    (helpers/'fec').write_text('#!/bin/sh\nexport LD_LIBRARY_PATH="$(dirname "$0")"\nexec "$(dirname "$0")/fec-real" "$@"\n')
    (helpers/'fec').chmod(0o700)
    fetch_tools(root)
    tool=load_tool(root/'avbtool.py')
    with zipfile.ZipFile('r3.zip') as ota:
        oldvb=ota.read('vbmeta.img')
        require(sha(oldvb)==BASE_VBMETA,'Not r3')
    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
        list(pool.map(unfold,DYNAMIC))
    return root, tool, updater, cert, oldvb, public, password


def report_pair(root, tool, updater, cert, oldvb, public, password, source_hash):
    require(digest(root/'product.img')==source_hash,'Unexpected starting product')
    prepare_product(root,public)
    newvb=sign_root(root,tool,oldvb)
    newhash=digest(root/'product.img')
    ops,forward,reverse=differences(root/'original-product.img',root/'product.img')
    start=package(root,updater,cert,'usb-report',source_hash,newhash,oldvb,newvb,ops,forward)
    end=package(root,updater,cert,'restore-product',newhash,source_hash,newvb,oldvb,ops,reverse)
    command('cp',str(start),str(end),'.')
    tool7=shutil.which('7zz') or shutil.which('7z')
    rc=subprocess.run([tool7,'a','-t7z','-mhe=on','-mx=0','-p'+password,'diagnostic.7z',
                       start.name,end.name],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    require(rc.returncode==0,'Private archive error')
    print('Private boot diagnostics and rollback',digest(Path('diagnostic.7z')))


if __name__ == '__main__':
    report_pair(*inputs_for_build(),BASE_PRODUCT)
