# SPDX-License-Identifier: GPL-2.0
"""Recreate the Samsung 25C10 DT contract from two fixed public source revisions."""
from pathlib import Path
import shutil
import sys

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent/'kernel5'), str(HERE.parent/'k414')]
from compare import reserved_block, DTS
from a75 import enable_a75, replace_once
OLD = Path('../linux-4.14')


def between(text, start, end):
    first = text.index(start)
    return text[first:text.index(end, first)]


def board():
    old = OLD/DTS
    mach = DTS/'ums512-mach.dtsi'
    text = mach.read_text()
    text = replace_once(text, reserved_block(mach), reserved_block(old/mach.name))
    # 64K aligned free interval after fb and immediately before the immutable
    # DXJ5 display writeback reservation. Move the consumer and its reservation.
    assert text.count('0xfff70000') == 2
    text = text.replace('0xfff70000', '0xff550000').replace('rebootescrow@fff70000','rebootescrow@ff550000')
    text = replace_once(text, 'sustainable-power = <5800>;', 'sustainable-power = <3000>;')
    mach.write_text(text)
    soc = DTS/'ums512.dtsi'
    tables = between((old/soc.name).read_text(), 'cpufreq_clus0: cpufreq-clus0', 'gic: interrupt-controller')
    assert tables.count('sprd,cpufreq-temp-threshold = <75>') == 6
    tables = tables.replace('sprd,cpufreq-temp-threshold = <75>', 'sprd,cpufreq-temp-threshold = <65>')
    text = soc.read_text()
    text = replace_once(text, between(text, 'cpufreq_cluster0: cpufreq-cluster0', 'timer {'), tables)
    soc.write_text(text.replace('&cpufreq_cluster', '&cpufreq_clus'))
    chip = DTS/'sharkl5Pro.dtsi'
    donor = (old/chip.name).read_text()
    text = chip.read_text()
    ap = between(donor, 'cpudvfs_dev: cpudvfs-dev@322a8000', 'watchdog@322f0000')
    text = replace_once(text, between(text, 'apcpu_dvfs: apcpu-dvfs', 'topdvfs_controller:'), ap)
    # Preserve the 5.4 multimedia controller and its bindings. Only import
    # the K4 cpu supply references and the two CPU children.
    supply = between(donor, 'dcdc_cpu0: dcdc-cpu0', 'dvfs_dcdc_cpu0_supply:')
    text = replace_once(text, 'dcdc_mm: dcdc-mm {', supply+'dcdc_mm: dcdc-mm {')
    text = replace_once(text, 'device-dcdc-cells = <&dcdc_mm>, <&dcdc_modem>;',
        'cpu-dcdc-cells = <&dcdc_cpu0>, <&dcdc_cpu1>;\n\t\t\t\tdevice-dcdc-cells = <&dcdc_mm>, <&dcdc_modem>;')
    text = replace_once(text, 'dvfs_bin_cpu0: dvfs-bin@17',
        'dvfs_bin_dsu: dvfs-bin@13 { reg = <0x13 0x4>; bits = <0 3>; };\n\t\tdvfs_bin_cpu0: dvfs-bin@17')
    for suffix in ('', '    8    1'):
        row = ('850000  800000' if suffix else '850000    800000')+suffix
        text = replace_once(text, row+'\n', row+'\n'+'\n'.join(
            '\t\t\t\t\t'+str(rate)+'    800000'+suffix for rate in (900000,950000))+'\n')
    text = replace_once(text, 'sprd,dvfs-range-max = <4>;', 'sprd,dvfs-range-max = <6>;')
    chip.write_text(text)
    t618 = DTS/'ums512-t618dvfs.dtsi'
    # Both SoC files were included at the top of ums512.dts. Re-including
    # them after the board settings restores the default disabled status.
    opp = (old/t618.name).read_text().replace('-75 =','-65 =')
    for include in ('sharkl5Pro.dtsi','ums512.dtsi'):
        opp = replace_once(opp, '#include "' + include + '"', '')
    t618.write_text(opp)
    enable_a75(t618)
    board = DTS/'ums512.dts'
    parts = HERE.parent/'kernel5'
    labels = (parts/'dxj5-labels.dtsi').read_text()
    labels = labels[labels.index('&{/firmware/android}'):]
    audio = (old/'Tab_A8/Tab_A8_audio.dtsi').read_text()
    text = board.read_text()
    assert text.rstrip().endswith('};') and text.count('&sound_vbc_v4_sprd_codec {') == 1
    text = text[:text.index('&sound_vbc_v4_sprd_codec {')] + audio
    text += '\n/ { sprd-fm { compatible = "sprd,marlin3-fm"; sprd,name = "sprd-fm"; }; };\n'
    text += '&i2s0 { compatible = "unisoc,i2s", "sprd,i2s"; status = "okay"; };\n'
    text += '&sound_sprd_ap_alliis { status = "okay"; };\n'
    text += '/ { charger-manager { samsung,dxj5-sgm4154x; }; };\n'
    board.write_text(text + '\n#include "ums512-t618dvfs.dtsi"\n' +
                     labels + (parts/'dxj5-memory.dtsi').read_text())
