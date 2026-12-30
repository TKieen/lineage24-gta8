# SPDX-License-Identifier: Apache-2.0
"""Collect exactly the Android fec host utility and its shared libraries from build 8."""
import concurrent.futures
import json
import os
from pathlib import Path
import shutil
import subprocess
import zipfile

from check_volumes import download_artifact
from recovery_inputs import ci_dir, digest, require

base = Path(__file__).resolve().parents[2]
lock = json.loads((base/'config/package-8.json').read_text())
require(str(lock['run']) == '52569146700', 'Expected original host-tool stages')
root = ci_dir().with_name('host-fec')
root.mkdir()
os.chdir(root)
tools = root/'host/linux-x86'
final = root/'fec-tools'
final.mkdir()


def stage(name):
    info = lock['artifacts'][name]
    package = root/(name+'.zip')
    download_artifact(info['id'], int(lock['run']), info['bytes'], info['sha256'], package)
    member = name+'.tar.zst'
    with zipfile.ZipFile(package) as z, z.open(member) as entry, open(member,'xb') as out:
        shutil.copyfileobj(entry, out, 1048576)
    print('Verified', name, flush=True)
    return member


plan_tar = stage('plan')
plan = json.loads(subprocess.check_output(['tar','--zstd','-xOf',plan_tar,'plan.json']))
stages = []
for name, cfg in plan['stages'].items():
    targets = [p for p in cfg['exports'] if p.endswith('/bin/fec') or
               ('host/linux-x86/lib64/' in p and p.endswith('.so'))]
    if name in lock['artifacts'] and targets:
        stages.append(name)
        print(name,len(targets),[p for p in targets if p.endswith('/fec')],flush=True)
for p in plan['stages']['image']['configured']:
    if 'fec' in p:
        print('Configured input',p,flush=True)
if 'install' not in stages:
    stages.append('install')
with concurrent.futures.ThreadPoolExecutor(max_workers=5) as pool:
    for tar in pool.map(stage, stages):
        members = subprocess.check_output(['tar','--zstd','-tf',tar],text=True).splitlines()
        wanted = [n for n in members if n == 'host/linux-x86/bin/fec' or
                  (n.startswith('host/linux-x86/lib64/') and n.endswith('.so'))]
        print('Matching tools', tar,len(wanted), 'fec:', [n for n in members if 'fec' in n.lower()][:10], flush=True)
        if wanted:
            require(all('..' not in Path(n).parts for n in wanted), 'Invalid tool path')
            subprocess.run(['tar','--zstd','--no-same-owner','-xf',tar,'--',*wanted],check=True)

tool = tools/'bin/fec'
require(tool.is_file() and not tool.is_symlink(), 'Missing original fec')
os.environ.pop('GH_TOKEN',None)
os.environ['LD_LIBRARY_PATH'] = str(tools/'lib64')
shared = subprocess.check_output(['ldd',str(tool)],text=True)
print(shared,flush=True)
require('not found' not in shared, 'Missing host dependencies')
shutil.copyfile(tool,final/'fec')
for line in shared.splitlines():
    if ' => ' not in line:
        continue
    value = Path(line.split(' => ')[1].split()[0])
    if value.is_relative_to(tools):
        require(value.resolve().is_relative_to(tools) and value.is_file(), 'Unexpected library target')
        shutil.copyfile(value,final/value.name)
for f in final.iterdir():
    f.chmod(0o755)
os.environ['LD_LIBRARY_PATH'] = str(final)
result=subprocess.check_output([str(final/'fec'), '--print-fec-size', '2086486016', '--roots', '2'],text=True)
print('FEC bytes for product data:',result)
require(0 < int(result) < 32000000,'FEC smoke test failed')
subprocess.run(['tar','--zstd','-cf','gta8-fec.tar.zst','-C',str(final),'.'],check=True)
print('Pinned compressed tool hash',digest(root/'gta8-fec.tar.zst'))
