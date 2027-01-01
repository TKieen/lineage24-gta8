# SPDX-License-Identifier: GPL-2.0
from pathlib import Path
import sys,json,shutil
sys.path.insert(0,'ci-gta8/kernel5')
from compare import extract_board, probe, ranges, collisions, read, OUT

OUT.mkdir(exist_ok=True)
labels = extract_board()
name = 'sm-x205'
d = probe(Path('linux'), 'ums512', name, labels)
shutil.copyfile(OUT/name/'compile.log','log/dtc.log')
if not d.get('applied') or d['missing']:
    print(Path('log/dtc.log').read_text()[-1500:])
    raise ValueError(str(d))
# DXJ5 puts JEITA profiles in /charger-manager. Linux 5.4 expects them
# on each battery. Copy the immutable values and check both views after
# overlay application. Do not edit the Samsung DTBO.
tables={}
for index in range(3):
    p='/battery'+(str(index) if index else '')
    suffix='-'+str(index) if index else ''
    limit=read(name,p,'constant_charge_voltage_max_microvolt','u')
    fields={'constant-charge-voltage-max-microvolt':limit}
    for s in ('unknown','sdp','cdp','dcp','fchg','flash','wl-bpp','wl-epp'):
        prop=s+'-jeita-temp-table'
        v=read(name,'/charger-manager','cm-'+prop+suffix,'u')
        assert len(v.split())==20
        fields[prop]=v
    tables[p]=fields
with Path('linux/arch/arm64/boot/dts/sprd/ums512.dts').open('a') as out:
    for p,props in tables.items():
        out.write('\n/ { '+p[1:]+' {\n')
        for key,values in props.items():
            out.write('\t'+key+' = <'+values+'>;\n')
        out.write('}; };\n')
d=probe(Path('linux'), 'ums512', name, labels)
shutil.copyfile(OUT/name/'compile.log','log/dtc.log')
assert d.get('applied') and not d['missing']
ids=read(name,'/charger-manager','monitored-battery','u').split()
for index,(p,props) in enumerate(tables.items()):
    assert read(name,p,'phandle','u')==ids[index]
    for key,values in props.items():
        assert read(name,p,key,'u')==values
d['jeita_tables_checked']=24
x = ranges(name)
enabled={}
for sym in ('dpu dsi dphy mm_domain iommu_dispc sdio3 sdio1 spi2 i2c3 csi0 csi1 csi2 '
            'dcam isp cpp iommu_dcam iommu_isp iommu_cpp jpg iommu_jpg vdsp vsp vsp_pd '
            'iommu_vsp iommu_vdsp_msti iommu_vdsp_mstd iommu_vdsp_vdma iommu_vdsp_idma '
            'i2s0 sound_vbc_v4_sprd_codec sprd_audio_codec_ana').split():
    path=read(name,'/__symbols__',sym,'s')
    assert read(name,path,'status','s') in ('ok','okay'),(sym,path)
    enabled[sym]=path
d['enabled']=enabled
shutil.copyfile(OUT/name/'merged.dtb','log/merged.dtb')
shutil.copyfile(OUT/name/'reference.dtb','log/base.dtb')
assert len(x) == 23 and not collisions(x), collisions(x)
def cells(p,k):
    return list(map(int,read(name,p,k,'u').split()))
assert x['rebootescrow@ff550000'] == (0xff550000,0xff560000)
assert cells('/rebootescrow@0','reg') == [0,0xff550000,0,65536]
assert x['writeback-mem@ff562000'] == (0xff562000,0xfff80000)
assert x['ramoops@fff80000'] == (0xfff80000,0xfffc0000)
zone='/thermal-zones/soc-thmzone'
assert cells(zone,'sustainable-power') == [3000]
assert [cells(zone+'/trips/trip-point@'+str(i),'temperature')[0] for i in (0,1)]==[70000,85000]
cl='/cpufreq-clus1'
big='/soc/aon/cpudvfs-dev@322a8000/big-core-cluster'
for suffix in ('-1','-2'):
    assert cells(cl,'operating-points-T618'+suffix)[0]==2184000
    assert cells(cl,'operating-points-T618'+suffix+'-65')[0]<=2002000
    assert cells(big,'big-core-dvfs-tbl-T618'+suffix)[-1]==5
assert cells(cl,'sprd,cpufreq-temp-threshold') == [65]
gpu='/soc/mm/gpu@60000000'
assert cells(gpu,'sprd,dvfs-lists')[-12:]==[850000,800000,8,1,900000,800000,8,1,950000,800000,8,1]
assert cells(gpu,'operating-points')[-4:]==[900000,800000,950000,800000]
assert cells(gpu,'sprd,dvfs-range-max')==[6]
assert cells('/sipc-virt/core@5','sprd,smem-info')==[0x87800000,0x87800000,0x800000,0x88300000,0x88300000,0x80000]
d.update(regions=x,overlap=collisions(x),thermal=[3000,70000,85000],a75_khz=2184000,gpu_khz=950000,
         board='SM-X205 DXJ5 B5',tested_on_device=False,flashable=False)
Path('log/board.json').write_text(json.dumps(d,indent=2)+'\n')
print('DXJ5: 59 labels, 23 disjoint regions, thermal thresholds and OC tables verified.')
