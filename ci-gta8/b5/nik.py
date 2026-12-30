# SPDX-License-Identifier: Apache-2.0
"""One-off product-only build. Use the public clean base, never upload device data."""
from pathlib import Path
import concurrent.futures
import ctypes
import hashlib
import io
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import zipfile
import xml.etree.ElementTree as ET

import brotli
import product_report as pair
from check_volumes import CERT, UPDATER, download_artifact, sign
from clean_r3c import PRODUCT, VBMETA, APK_HASH
from recovery_inputs import ci_dir, digest, fetch_tools, require, public_input, AVB_ROOT
from recovery_only import invoke, sha
from dxj5_avb import load_tool, DYNAMIC

HERE = Path(__file__).resolve().parent
NIK_SHA = 'bad7cc1627bc10388023bc61b016e6dc49cc68057e525aa93997b2681a4624ba'
NIK = 'NikGapps-core-arm64-17-20261119-signed.zip'
USB_PRODUCT = 'bf76824b282b9c581cab059c9c8523679bf529f27cb4987f37c36fb3c9ffb487'
USB_ROOT = '9e45411a04ee65f10020007af92d26db9902cc85d6914fc3814bd28406e451dd'
SCRIPT = 'META-INF/com/google/android/updater-script'
# Only public rollback block coordinates. No ADB key material in this build.
USB_BLOCKS = {0, 1, 98306, 3, 513409, 513411, 513415, 10, 11, 517267, 513430, 513431, 517157, 42, 514743, 142397, 515142, 510409, 510537, 510541, 517201, 514003, 509396, 509397, 513494, 517203, 509403, 509404, 509405, 517469, 517215, 515168, 515424, 517218, 517220, 515431, 125549, 125550, 125551, 516847, 516848, 516849, 516850, 516851, 509429, 510197, 516852, 141944}
BASE_SHA = 'c666462dd13a775e66e271037f167ae54b0e2152cb16e384e82e913a2466b714'


def fetch():
    file = Path('nik-source.zip')
    rel = 'project/nikgapps/Releases/Android-17/19-Nov-2026/' + NIK
    urls = ['https://downloads.sourceforge.net/' + rel,
            'https://sourceforge.net/projects/nikgapps/files/Releases/Android-17/19-Nov-2026/'+NIK+'/download']
    urls += ['https://'+h+'.dl.sourceforge.net/'+rel for h in ('pilotfiber','netix','phoenixnap','master','versaweb','deac-riga','freefr')]
    for url in urls:
        proc = subprocess.run(['curl','--proto','=https','--proto-redir','=https','--fail',
                               '--location','--silent','--show-error','--max-time','70',
                               '--connect-timeout','10','--max-filesize','143264315','-o',file,url])
        if proc.returncode == 0 and file.stat().st_size == 143264315 and digest(file) == NIK_SHA:
            print('Verified original NikGapps Core release', NIK_SHA)
            return
    raise RuntimeError('No mirror returned the pinned archive')


def inputs():
    root = ci_dir()
    root.mkdir(mode=0o700)
    os.chdir(root)
    download_artifact(18234580055,52733518009,1633865675,BASE_SHA,Path('r3.zip'))
    download_artifact(18230393706,52727846994,3532834,
                      '6c52a2174d7a175998577be8032228c12b618ccaffeb96eba1fa7e59799f266a',
                      Path('gta8-fec.tar.zst'))
    os.environ.pop('GH_TOKEN',None)
    helpers=root/'fec-bin'
    helpers.mkdir(mode=0o700)
    members=pair.command('tar','--zstd','-tf','gta8-fec.tar.zst').decode().splitlines()
    require(all(m=='./' or re.fullmatch(r'\./(fec|[a-zA-Z0-9_+.-]+\.so)',m)
                for m in members), 'Unexpected host archive paths')
    pair.command('tar','--zstd','--no-same-owner','-xf','gta8-fec.tar.zst','-C',helpers)
    os.environ['PATH']=str(helpers)+os.pathsep+os.environ['PATH']
    (helpers/'fec').rename(helpers/'fec-real')
    (helpers/'fec').write_text('#!/bin/sh\nexport LD_LIBRARY_PATH="$(dirname "$0")"\nexec "$(dirname "$0")/fec-real" "$@"\n')
    (helpers/'fec').chmod(0o700)
    fetch_tools(root)
    tool=load_tool(root/'avbtool.py')
    with zipfile.ZipFile('r3.zip') as z:
        vb,up,cert=z.read('vbmeta.img'),z.read(UPDATER),z.read(CERT)
        require(sha(vb)==VBMETA and sha(up)=='0510960df6cfb5b2bce75518ad5c35f39da07dc23727a7cd59ed8e2b976a20f7'
                and sha(cert)=='a4384ba815b9499a5ce349b4e33c1755278873fe2eac150a068823f526e6dbde','Wrong base')
    pair.HASHES['product']=PRODUCT
    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
        list(pool.map(pair.unfold,DYNAMIC))
    return root,tool,vb,up,cert


def payload():
    source=HERE/'nik-source.zip'
    require(digest(source)==NIK_SHA,'NikGapps source mismatch')
    files={}
    with zipfile.ZipFile(source) as z:
        require(not z.testzip(),'Outer CRC')
        for stem in ['GoogleContactsSyncAdapter','GoogleCalendarSyncAdapter','GoogleServicesFramework',
                     'GooglePlayStore','GmsCore']:
            with zipfile.ZipFile(io.BytesIO(z.read('AppSet/Core/'+stem+'.zip'))) as q:
                require(not q.testzip() and b'clean_flash_only="false"' in q.read('installer.sh'),stem)
                for name in q.namelist():
                    if not name.startswith('___'):
                        continue
                    dest=name.replace('___','/')
                    require(re.fullmatch(r'/(app|priv-app|etc|lib64|lib|overlay|framework)/[-.\w/]+',dest)
                            and '..' not in dest and dest not in files, 'Unexpected path '+dest)
                    files[dest]=q.read(name)
    require(len(files)==36 and sum(map(len,files.values()))==303190124,'Unexpected payload')
    # Synthesize only the declared library XMLs whose corresponding jar exists.
    for name in ('com.google.android.maps','com.google.android.dialer.support'):
        jar='/framework/'+name+'.jar'
        require(jar in files,jar)
        files['/etc/permissions/'+name+'.xml']=(
            '<permissions><library name="'+name+'" file="/product'+jar+'"/></permissions>\n').encode()
    granted=set()
    for k,data in files.items():
        if k.endswith('.xml'):
            tree=ET.fromstring(data)
            for item in tree.iter('privapp-permissions'):
                granted.add(item.attrib.get('package'))
    require({'com.google.android.gsf','com.google.android.gms','com.android.vending'}<=granted,
            'Missing Android privileged permissions')
    require(sum(k.endswith('.apk') for k in files)==6, 'APK count')
    return files


def debug(image,cmd):
    return pair.command('debugfs','-R',cmd,image)


def selabel():
    contexts=[]
    for img,file in [('system','/system/etc/selinux/plat_file_contexts'),('system_ext','/etc/selinux/system_ext_file_contexts'),
                     ('product','/etc/selinux/product_file_contexts'),('vendor','/etc/selinux/vendor_file_contexts')]:
        out=Path(img+'.contexts')
        debug(img+'.img','dump '+file+' '+str(out))
        if out.exists():
            contexts.append(out.read_bytes())
        elif img=='system':
            raise RuntimeError('Missing platform file contexts')
    Path('rom.contexts').write_bytes(b'\n'.join(contexts)+b'\n')
    lib=ctypes.CDLL('libselinux.so.1')
    ptr,cs,ui=ctypes.c_void_p,ctypes.c_char_p,ctypes.c_uint
    class Opt(ctypes.Structure):
        _fields_=[('kind',ctypes.c_int),('value',cs)]
    lib.selabel_open.argtypes=[ui,ctypes.POINTER(Opt),ui]
    lib.selabel_open.restype=ptr
    lib.selabel_lookup_raw.argtypes=[ptr,ctypes.POINTER(cs),cs,ctypes.c_int]
    lib.freecon.argtypes=[cs]
    h=lib.selabel_open(0,ctypes.byref(Opt(3,b'rom.contexts')),1)
    require(h,'Cannot open SELinux contexts')
    def lookup(path,mode):
        result=cs()
        require(lib.selabel_lookup_raw(h,ctypes.byref(result),('/product'+path).encode(),mode)==0,
                'Unlabelled '+path)
        value=result.value
        lib.freecon(result)
        require(value.startswith(b'u:object_r:') and value.endswith(b':s0'),'Label')
        return value
    return lookup


def build(root,files):
    target=Path('product.img')
    lookup=selabel()
    shutil.copyfile(target,'clean.img')
    with target.open('r+b') as f:
        f.truncate(pair.EXT)
    cmds=[]
    folders=set()
    for path in files:
        folders.update(str(t) for t in Path(path).parents if str(t)!='/')
    entries={}
    for i,path in enumerate(sorted(folders,key=lambda s:(s.count('/'),s))+sorted(files)):
        info=debug(target,'stat '+path)
        is_dir=path in folders
        if b'Inode:' in info:
            if is_dir:
                require(b'Type: directory' in info,'Symlink or non-directory '+path)
                continue
            debug(target,'dump '+path+' existing-'+str(i))
            require(Path('existing-'+str(i)).read_bytes()==files[path],'Conflicting ROM file '+path)
            continue
        if is_dir:
            cmds.append('mkdir '+path)
            mode=stat.S_IFDIR|0o755
        else:
            name='payload-'+str(i)
            Path(name).write_bytes(files[path])
            cmds.append('write '+name+' '+path)
            mode=stat.S_IFREG|0o644
        label=lookup(path,mode)
        Path('label-'+str(i)).write_bytes(label+b'\0')
        cmds.extend([f'sif {path} uid 0',f'sif {path} gid 0',f'sif {path} mode 0{mode:o}',
                     f'ea_set -f label-{i} {path} security.selinux'])
        entries[path]=(i,mode,label)
    Path('populate.cmd').write_text('\n'.join(cmds)+'\n')
    out=pair.command('debugfs','-w','-f','populate.cmd',target)
    for key in (b'File not found',b'Usage:',b'Could not allocate',b'not a directory'):
        require(key not in out,'debugfs failed '+repr(key))
    for path,(i,mode,label) in entries.items():
        debug(target,'ea_get -f check-label-'+str(i)+' '+path+' security.selinux')
        require(Path('check-label-'+str(i)).read_bytes()==label+b'\0','Wrong SELinux label '+path)
        st=debug(target,'stat '+path)
        require(f'Mode:  0{mode&0o777:o}'.encode() in st or re.search(rb'Mode:\s+0'+
                f'{mode&0o777:o}'.encode()+rb'\b',st),'Wrong mode '+path)
        require(re.search(rb'User:\s+0\s+Group:\s+0\b',st),'Wrong owner '+path)
    for path,data in files.items():
        dest=Path('verifyfile')
        if dest.exists():dest.unlink()
        debug(target,'dump '+path+' verifyfile')
        require(digest(dest)==sha(data),'Payload mismatch '+path)
    debug(target,'dump /app/webview/webview.apk preserved.apk')
    require(digest(Path('preserved.apk'))==APK_HASH,'Changed WebView')
    subprocess.run(['e2fsck','-fn',target],check=True)
    print('All original payload bytes, permission XML, modes, SELinux and preserved WebView verified')
    key='testkey_rsa2048.pem'
    pub=public_input(AVB_ROOT+'test/data/'+key)
    require(len(pub)==1675 and hashlib.sha1(b'blob 1675\0'+pub).hexdigest() ==
            '867dcff54fcae594321503ec02978929bae1542f','Unexpected public Android test fixture')
    Path(key).write_bytes(pub)
    invoke(root,'avbtool.py','add_hashtree_footer','--image',target,'--partition_name','product',
           '--partition_size',pair.SIZE,'--algorithm','SHA256_RSA2048','--key',key,
           '--salt',sha(b''),'--prop','com.android.build.product.os_version:17',
           '--prop','com.android.build.product.fingerprint:',
           '--prop','com.android.build.product.security_patch:2026-11-01','--rollback_index',0)
    require(target.stat().st_size==pair.SIZE,'Product geometry')
    invoke(root,'avbtool.py','verify_image','--image',target,'--key',key)
    return {n:{'sha256':sha(v),'bytes':len(v),'label':lookup(n,stat.S_IFREG|0o644).decode()} for n,v in files.items()}

def changed():
    # Include the exact public clean blocks that replace the temporary USB profile too.
    require(len(USB_BLOCKS)==48 and max(USB_BLOCKS)<pair.SIZE//4096,'USB extents')
    spans=[]
    compressor=brotli.Compressor(quality=4)
    out=[]
    with open('clean.img','rb') as orig,open('product.img','rb') as target:
        for i in range(pair.SIZE//4096):
            a,b=orig.read(4096),target.read(4096)
            require(len(a)==len(b)==4096,'Truncated block')
            if a==b and i not in USB_BLOCKS:continue
            if spans and spans[-1][1]==i and i-spans[-1][0]<1024:
                spans[-1][1]+=1
            else:spans.append([i,i+1])
            out.append(compressor.process(b))
    out.append(compressor.finish())
    n=sum(b-a for a,b in spans)
    require(55000<n<150000,'Unexpected delta size '+str(n))
    lines=['4',str(n),'0','0']+['new 2,%d,%d'%(a,b) for a,b in spans]
    return ('\n'.join(lines)+'\n').encode(),b''.join(out)


def test_update(ops,data,expected):
    lines=ops.decode().splitlines()
    dec=brotli.Decompressor()
    pos=last=used=0
    remaining=b''
    check=hashlib.sha256()
    with open('clean.img','rb') as orig:
        for line in lines[4:]:
            cmd,a,b=line.split(',')
            a,b=int(a),int(b)
            require(cmd=='new 2' and last<=a<b<=pair.SIZE//4096,'Extent out of range')
            while last<a:
                stop=min(last+1024,a)
                check.update(orig.read(4096*(stop-last)))
                last=stop
            orig.seek(b*4096)
            last=b
            need=(b-a)*4096
            used+=b-a
            while need:
                while not remaining:
                    require(pos<len(data),'Truncated Brotli')
                    remaining=dec.process(data[pos:pos+32768])
                    pos+=32768
                take=min(need,len(remaining))
                check.update(remaining[:take])
                remaining=remaining[take:]
                need-=take
        while chunk:=orig.read(2**20):check.update(chunk)
    require(check.hexdigest()==expected and not remaining and pos>=len(data)
            and dec.is_finished() and int(lines[1])==used,'Offline replay failed')
    print('Replayed',used,'blocks with verified SHA-256',expected)


def package(root,up,cert,name,sources,target,vb,ops,data):
    test_update(ops,data,target)
    folder=root/name
    folder.mkdir()
    script=(HERE/'probe.edify').read_text().replace('@ACTION@',name).replace('expected r3b','expected r3c')
    require('format(' not in script and 'reboot(' not in script and script.count('block_image_update(')==1
            and script.count('/dev/block/by-name/')==1 and '/dev/block/by-name/vbmeta' in script,'Write scope')
    guard=(HERE/'nik-guard.sh').read_text().replace('@INPAIRS@',sources).replace('@NEWPRODUCT@',target).replace('@NEWROOT@',sha(vb))
    subprocess.run(['sh','-n'],input=guard.encode(),check=True)
    f={UPDATER:up,SCRIPT:script.encode(),'verify-pair.sh':guard.encode(),
       'META-INF/com/android/metadata':b'ota-type=BLOCK\npre-device=gta8\nota-required-cache=0\n',
       'product.new.dat.br':data,'product.patch.dat':b'','product.transfer.list':ops,'vbmeta.img':vb}
    os.chdir(folder)
    try:sign(f,cert,name)
    finally:os.chdir(root)
    path=folder/(name+'-SM-X205-DXJ5.zip')
    with zipfile.ZipFile(path) as ota:
        require(not ota.testzip() and ota.getinfo('product.new.dat.br').compress_type==0,'Signed ZIP check')
    return path


def main():
    root,tool,old,up,cert=inputs()
    index=build(root,payload())
    vb=pair.sign_root(root,tool,old)
    target=digest(Path('product.img'))
    require(digest(Path('clean.img'))==PRODUCT,'Stock backup')
    print('Updated product',target,'signed vbmeta',sha(vb))
    clean=VBMETA+'/'+PRODUCT
    usb=USB_ROOT+'/'+USB_PRODUCT
    forward=package(root,up,cert,'nik-core-r3c',clean+'|'+usb,target,vb,*changed())
    with zipfile.ZipFile('r3.zip') as src:
        ops=src.read('product.transfer.list')
        data=src.read('product.new.dat.br')
    require(ops.decode().splitlines()[1]==str(pair.SIZE//4096),'Rollback requires full coverage')
    # A full clean product permits recovery even if the forward transfer was interrupted.
    allowed='|'.join(x+'/*' for x in (sha(vb),VBMETA,USB_ROOT))
    undo=package(root,up,cert,'restore-clean-r3c',allowed,PRODUCT,old,ops,data)
    record=dict(base=BASE_SHA,nik=NIK_SHA,source_product=PRODUCT,source_vbmeta=VBMETA,target_product=target,
                target_vbmeta=sha(vb),files=index,packages={f.name:digest(f) for f in [forward,undo]})
    with zipfile.ZipFile('delivery.zip','x',zipfile.ZIP_STORED) as z:
        z.write(forward,forward.name)
        z.write(undo,undo.name)
        z.writestr('manifest.json',json.dumps(record,indent=2)+'\n')
    subprocess.run(['openssl','cms','-encrypt','-binary','-aes-256-cbc','-outform','DER',
                    '-in','delivery.zip','-out','nik-r3c.cms',HERE/'nik-delivery.pem'],check=True)
    print('Verified delivery SHA256',digest(Path('delivery.zip')))


if __name__=='__main__':
    if sys.argv[1:]==['fetch']:fetch()
    elif sys.argv[1:]==['package']:main()
    else:raise ValueError('Use fetch or package')
