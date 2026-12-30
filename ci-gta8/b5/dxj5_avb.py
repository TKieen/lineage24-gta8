#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Authenticated DXJ5 packaging for the existing non-A/B gta8 image stage.

Keep OEM verification on the physical partitions, sign all four dynamic
hashtrees directly in the top-level VBMeta, and leave every child image intact.
Only Linux CI generates the new root and the OTA. This tool never opens USB.
"""
import argparse
import base64
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile

THIS = Path(__file__).resolve().parent
TOOL_SHA = 'aa080bb3dd613cbbcaea410a8cff62225811fc79a4af05613a63ec3acec7ab92'
REFERENCE_SHA = 'a3f46ec7aac1277ad66c14ab5a7a9133ff7cae250842a8c35b4897d1b0a75ff9'
OEM_KEY = 'b8218ef2127a93701d4f4a575a21c0d61d1e44f6cb1017c7f74fb0690d3e51ce'
DEVELOPMENT_KEY = '7728e30f50bfa5cea165f473175a08803f6a8346642b5aa10913e9d9e6defef6'
DYNAMIC = ('system', 'vendor', 'product', 'system_ext')
OEM = {'prism': 9, 'optics': 10, 'socko': 11}
SLOTS = {'boot': 2, **OEM}
FIRMWARE = 'X205XXS5DXJ5'
GATE = 'assert(getprop("ro.bootloader") == "X205XXS5DXJ5" || abort("Expected SM-X205 on X205XXS5DXJ5. No installation performed."));'
PACKAGE = 'lineage-24.0-UNOFFICIAL-gta8-SM-X205-DXJ5-B5-r2.zip'
KEYS = {
    'system': 'e15e2365469ce672a91d02cc8d9c2f29b787481e574d3b56ac774153d7ced614',
    'vendor': '2bed47451bc698e9e82d92a6668bd03ab6cf8dd1a144341cb7f426f20b2879cf',
    'product': '22de3994532196f61c039e90260d78a93a4c57362c7e789be928036e80b77c8c',
    'boot': DEVELOPMENT_KEY,
    'recovery': DEVELOPMENT_KEY,
}
ORDER = '70259e915b2936b5026335a133ceec6e00a6f6e76b7d418d3bc349c686c73997'
ZIP_ROOT = '/mnt/work/soong-avd-probe/target/product/gta8/obj/PACKAGING/target_files_intermediates/lineage_gta8-target_files'
ANCHOR = 'add_img_to_target_files -a -v -p /mnt/work/soong-avd-probe/host/linux-x86 ' + ZIP_ROOT + ' ) && (find '


def require(value, message):
    if not value:
        raise ValueError(message)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def load_tool(path):
    path = path.resolve(strict=True)
    require(sha(path.read_bytes()) == TOOL_SHA, 'avbtool source differs from the pinned revision')
    spec = importlib.util.spec_from_file_location('gta8_pinned_avb', str(path))
    tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool)
    return tool


def signed(tool, block, key_hash):
    head = tool.AvbVBMetaHeader(block[:256])
    start = 256 + head.authentication_data_block_size
    end = start + head.auxiliary_data_block_size
    require(head.algorithm_type != 0 and head.flags == 0 and head.rollback_index == 0
            and end <= len(block) and not any(block[end:]), 'Unexpected AVB header or padding')
    require(head.public_key_offset + head.public_key_size <= head.auxiliary_data_block_size
            and head.descriptors_offset + head.descriptors_size <= head.auxiliary_data_block_size,
            'Invalid AVB sections')
    pos = start + head.public_key_offset
    key = block[pos:pos+head.public_key_size]
    require(sha(key) == key_hash and tool.verify_vbmeta_signature(head, block[:end]),
            'Unexpected public key or invalid VBMeta signature')
    pos = start + head.descriptors_offset
    ds = tool.parse_descriptors(block[pos:pos+head.descriptors_size])
    return block[:end], key, ds


def factory(tool):
    raw = (THIS/'dxj5-public-avb.json').read_bytes()
    require(sha(raw) == REFERENCE_SHA, 'Unexpected DXJ5 metadata reference')
    ref = json.loads(raw)
    require(ref['model']=='SM-X205' and ref['region']=='XEV' and ref['firmware']==FIRMWARE
            and ref['public_key_sha256']==OEM_KEY and set(ref['partitions'])==set(OEM),
            'Unexpected stock profile')
    blocks = {}
    for name, slot in OEM.items():
        entry = ref['partitions'][name]
        b = base64.b64decode(entry['signed_metadata_b64'],validate=True)
        require(len(b)==2176 and sha(b)==entry['metadata_sha256'] and entry['slot']==slot,
                'Wrong stock block '+name)
        exact, public_key, ds = signed(tool, b, OEM_KEY)
        require(len(ds)==1 and isinstance(ds[0], tool.AvbHashtreeDescriptor)
                and ds[0].partition_name==name and ds[0].root_digest and ds[0].tree_size>0
                and exact==b, 'Not the stock hash tree for '+name)
        blocks[name] = b
    return public_key, blocks


def inspect_root(tool, data):
    root, key, descs = signed(tool, data, DEVELOPMENT_KEY)
    require(0 < len(data) <= 1048576 and len(data)%4096 == 0, 'Bad X205 VBMeta size')
    chains = {}
    trees = {}
    for desc in descs:
        if isinstance(desc, tool.AvbChainPartitionDescriptor):
            n=desc.partition_name
            require(n in SLOTS and n not in chains and desc.rollback_index_location==SLOTS[n],
                    'Unexpected or repeated AVB chain '+n)
            require(sha(desc.public_key)==(DEVELOPMENT_KEY if n=='boot' else OEM_KEY),
                    'Chain public key mismatch '+n)
            chains[n]=desc.rollback_index_location
        elif isinstance(desc,tool.AvbHashtreeDescriptor):
            n=desc.partition_name
            require(n in DYNAMIC and n not in trees and desc.root_digest and desc.tree_size>0,
                    'Wrong or missing hashtree '+n)
            trees[n]=bytes(desc.encode())
        elif not isinstance(desc,(tool.AvbPropertyDescriptor, tool.AvbKernelCmdlineDescriptor)):
            raise ValueError('Unknown root descriptor '+type(desc).__name__)
    require(chains==SLOTS and set(trees)==set(DYNAMIC) and len(set(chains.values()))==len(chains),
            'Incomplete DXJ5 verification graph')
    return root, descs, trees


def image_meta(tool,path,part):
    image=tool.ImageHandler(str(path),read_only=True)
    footer,head,ds,_=tool.Avb()._parse_image(image)
    require(footer and head.flags==0 and head.rollback_index==0,'Unexpected child image '+part)
    image.seek(footer.vbmeta_offset)
    data=image.read(footer.vbmeta_size)
    if part in KEYS:
        block,key,ds=signed(tool,data,KEYS[part])
    else:
        # In the original build, system_ext's trust anchor is the signed root.
        require(part=='system_ext' and head.algorithm_type==0, 'Unexpected child key configuration')
        block,key=data,None
    relevant=[d for d in ds if isinstance(d,(tool.AvbHashtreeDescriptor,tool.AvbHashDescriptor))]
    require(len(relevant)==1 and relevant[0].partition_name==part, 'Wrong descriptor in '+part)
    return block,key,bytes(relevant[0].encode())


def assert_guard(hook):
    text=hook.read_text()
    line='def FullOTA_InstallBegin(info):\n'
    require(text.count(line)==1 and 'Expected SM-X205' in text and '== "x205"' in text
            and GATE not in text and 'IMAGES/vbmeta.img' in text,'Missing model gate in release hook')
    text=text.replace(line,line+'    info.script.AppendExtra('+repr(GATE)+')\n')
    compile(text,'releasetools.py','exec')
    hook.write_text(text)


def build(tool,path):
    require(os.environ.get('TARGET_PRODUCT')=='lineage_gta8' and Path.cwd()==Path('/mnt/source')
            and sys.platform=='linux' and str(path)==ZIP_ROOT, 'Must run inside the gta8 CI image rule')
    images=path/'IMAGES'
    root=images/'vbmeta.img'
    misc=dict(line.split('=',1) for line in (path/'META/misc_info.txt').read_text().splitlines()
              if '=' in line and not line.startswith('#'))
    keyfile='external/avb/test/data/testkey_rsa4096.pem'
    require(misc.get('avb_enable')=='true' and misc.get('avb_vbmeta_key_path')==keyfile
            and misc.get('avb_vbmeta_algorithm')=='SHA256_RSA4096'
            and misc.get('avb_vbmeta_args','').split()==['--padding_size','4096'],
            'Changed baseline AVB signing settings')
    old,_,ds=signed(tool,root.read_bytes(),DEVELOPMENT_KEY)
    old_slots={x.partition_name:x.rollback_index_location for x in ds if isinstance(x,tool.AvbChainPartitionDescriptor)}
    require(old_slots=={'boot':2,'system':9,'product':10,'vendor':11},
            'Unexpected input chain, re-evaluate rollback locations')
    stock_key,stock=factory(tool)
    children={name:image_meta(tool,images/(name+'.img'),name)
              for name in ('boot','recovery',*DYNAMIC)}
    require(not any((images/(n+'.img')).exists() for n in OEM),'Stock images must not be packaged')
    with tempfile.TemporaryDirectory(dir='/mnt/work') as tmp:
        tmp=Path(tmp)
        new=tmp/'vbmeta.img'
        keys={}
        for name,value in [('stock',stock_key),('boot',children['boot'][1])]:
            f=tmp/(name+'.avbpubkey')
            f.write_bytes(value)
            keys[name]=f
        chains=[f"{name}:{slot}:{keys['boot' if name=='boot' else 'stock']}" for name,slot in SLOTS.items()]
        # All keys are those pinned by the source or by the public factory reference.
        cmd=['/usr/bin/python3','-I','-B',str(tool.__file__),'make_vbmeta_image',
             '--output',str(new),'--algorithm',misc['avb_vbmeta_algorithm'],'--key',keyfile,
             '--padding_size','4096']
        for part in DYNAMIC:
            cmd += ['--include_descriptors_from_image',str(images/(part+'.img'))]
        for chain in chains:
            cmd += ['--chain_partition',chain]
        subprocess.run(cmd,check=True)
        root_blob,descriptors,trees=inspect_root(tool,new.read_bytes())
        for name in DYNAMIC:
            require(trees[name]==children[name][2], 'Direct descriptor changed: '+name)
            (tmp/(name+'.img')).symlink_to(images/(name+'.img'))
        # Verify each in-scope hash tree and compare all delegated keys and locations.
        # The three unchanged OEM partitions are checked on the PC, never uploaded.
        tool.Avb().verify_image(str(new),None,chains,False,False)
        tool.Avb().verify_image(str(images/'boot.img'),None,None,False,False)
        tool.Avb().verify_image(str(images/'recovery.img'),None,None,False,False)
        # calculate_vbmeta_digest consumes signed metadata blocks only. Keep detached
        # public reference metadata in scratch, strictly outside the OTA target files.
        (tmp/'boot.img').symlink_to(images/'boot.img')
        for name,block in stock.items():
            (tmp/(name+'.img')).write_bytes(block)
        buf=io.BytesIO()
        tool.Avb().calculate_vbmeta_digest(str(new),'sha256',buf,'hex')
        calculated=buf.getvalue().decode().strip()
        acc=hashlib.sha256(root_blob)
        for desc in descriptors:
            if isinstance(desc,tool.AvbChainPartitionDescriptor):
                acc.update(children['boot'][0] if desc.partition_name=='boot' else stock[desc.partition_name])
        require(calculated==acc.hexdigest(),'AVB metadata digest cross-check failed')
        assert_guard(path/'META/releasetools.py')
        root.write_bytes(new.read_bytes())
        (path/'META/vbmeta_digest.txt').write_text(calculated+'\n')
        print('DXJ5 verified top-level metadata',sha(root.read_bytes()),'digest',calculated,flush=True)
        print('DXJ5 verified unchanged images and signed stock chains',SLOTS,flush=True)


def verify_zip(tool,path):
    _,blocks=factory(tool)
    with zipfile.ZipFile(path) as z:
        script=z.read('META-INF/com/google/android/updater-script').decode('utf8')
        require(script.count(GATE)==1 and script.index(GATE) < script.index('package_extract_file(')
                and script.index(GATE)<script.index('update_dynamic_partitions('),'DXJ5 gate missing or too late')
        require(set(re.findall(r'"/dev/block/by-name/([^"]+)"',script))=={'boot','vbmeta'},
                'Unexpected physical write target')
        require(not any(Path(n).name.lower() in {s+'.img' for s in OEM}|{'dtbo.img','modem.bin','uboot.bin'}
                        for n in z.namelist()),'Unexpected firmware payload')
        vb=z.read('vbmeta.img')
        root,descs,trees=inspect_root(tool,vb)
        for name in ('boot','recovery'):
            img=z.read(name+'.img')
            ft=tool.AvbFooter(img[-64:])
            block,key,d=signed(tool,img[ft.vbmeta_offset:ft.vbmeta_offset+ft.vbmeta_size],KEYS[name])
            require(any(isinstance(row,tool.AvbHashDescriptor) and row.partition_name==name for row in d),
                    'Expected signed child '+name)
            if name=='boot':
                blocks[name]=block
        acc=hashlib.sha256(root)
        for desc in descs:
            if isinstance(desc,tool.AvbChainPartitionDescriptor):
                acc.update(blocks[desc.partition_name])
        print(json.dumps(dict(dxj5_gate=True,device='SM-X205',bootloader=FIRMWARE,
            chains=SLOTS,trees=sorted(trees),flags=0,vbmeta_sha256=sha(vb),vbmeta_digest=acc.hexdigest(),
            factory_public_key_sha256=OEM_KEY,stock_images_in_zip=False,actual_boot_tested=False),sort_keys=True))


def check_recipe(data):
    rules=[line for line in data.splitlines() if ANCHOR.encode() in line]
    require(len(rules)==1 and sha(rules[0])==ORDER, 'Not the verified run 8 image recipe')
    require(data.count(ANCHOR.encode())==1,'Ambiguous package command')


def prepare(work):
    manifest=work/'manifests/build-lineage_gta8.ninja'
    data=manifest.read_bytes()
    check_recipe(data)
    dest=work/'dxj5'
    dest.mkdir()
    for f in ('dxj5_avb.py','dxj5-public-avb.json'):
        shutil.copyfile(THIS/f,dest/f)
    call='( /usr/bin/python3 -I -B /mnt/work/dxj5/dxj5_avb.py build ) && (find '
    replacement=ANCHOR.removesuffix('(find ')+call
    manifest.write_bytes(data.replace(ANCHOR.encode(),replacement.encode()))
    print('Pinned DXJ5 signing step inserted after add_img_to_target_files and before OTA generation.')


def main():
    ap=argparse.ArgumentParser()
    ap.add_argument('op',choices=('factory','build','verify'))
    ap.add_argument('--avbtool',type=Path,default=Path('/mnt/source/external/avb/avbtool.py'))
    ap.add_argument('--zip',type=Path)
    args=ap.parse_args()
    tool=load_tool(args.avbtool)
    if args.op=='factory':
        factory(tool)
        print('SM-X205 XEV DXJ5 public AVB signatures and stock slot mapping verified.')
    elif args.op=='build':
        build(tool,Path(ZIP_ROOT))
    else:
        require(args.zip is not None,'Missing OTA')
        verify_zip(tool,args.zip)


if __name__=='__main__':
    main()
