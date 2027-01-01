# SPDX-License-Identifier: Apache-2.0
"""Compile DT sources only. No boot image, installer or device access."""
import hashlib
import json
from pathlib import Path
import struct
import subprocess as sp

SOURCES = {
    '4.14': ('ismail-demirbas/TabA8-Extended-Kernel', '5772903422b1624ee1d53c1c0704445d995a77c9',
             'ums512', 'gta8xx_eur_open_defconfig'),
    '5.4': ('marohinmark/kernel_ums512_5.4', 'ead7c4e34de9a1465cb9badd7e0cf56691800b16',
            'ums512', 'sprd_sharkl5Pro_defconfig'),
    '5.15': ('encipherdev/linux-5.15-gta8', 'c42ed13bf5229917713009b7bcda0430156d6e8c',
             'ums512-samsung-gta8', 'gta8_defconfig'),
}
OUT = Path('out')
DTS = Path('arch/arm64/boot/dts/sprd')
BOARD = OUT / '25c10.dtbo'


def extract_board():
    image = Path('ci-gta8/b5/x205-dxj5-public.dtbo').read_bytes()
    magic, size, hdr, stride, count, start = struct.unpack_from('>6I', image)
    assert (magic, size, hdr, stride, count, start) == (0xd7b7ab1e, len(image), 32, 32, 5, 32)
    length, offset, ident = struct.unpack_from('>III', image, start + 2 * stride)
    data = image[offset:offset + length]
    assert ident == 0x1100 and hashlib.sha256(data).hexdigest() == (
        '1650da6dd89fd15aa6ebd5b23742aa82fe4a9b495688170d6c2c92a3f57e9789')
    BOARD.write_bytes(data)
    return set(sp.check_output(['fdtget', '-p', BOARD, '/__fixups__'], text=True).split())


def fetch(version, repo, ref):
    src = Path('linux-' + version)
    sp.run(['git', 'init', '-q', src], check=True)

    def git(*args):
        return sp.check_output(['git', '-C', src, *args], text=True).strip()

    git('remote', 'add', 'origin', 'https://github.com/' + repo + '.git')
    git('sparse-checkout', 'set', '--cone', str(DTS), 'include/dt-bindings',
        'arch/arm64/configs', 'arch/arm64/kernel', 'drivers/mmc/host', 'drivers/cpufreq')
    git('fetch', '--quiet', '--depth=1', '--no-recurse-submodules', '--filter=blob:none', 'origin', ref)
    git('checkout', '-q', '--detach', 'FETCH_HEAD')
    assert git('rev-parse', 'HEAD') == ref
    return src


def probe(src, stem, version, labels):
    out = OUT / version
    out.mkdir(exist_ok=True)
    base = out / 'reference.dtb'
    pp = src / (stem + '.pp')
    args = ['cpp', '-nostdinc', '-undef', '-D__DTS__', '-x', 'assembler-with-cpp',
            '-I', src/'include', '-I', src/DTS, src/DTS/(stem + '.dts'), '-o', pp]
    with (out/'compile.log').open('w') as log:
        for stage, cmd in [('cpp', args), ('dtc', ['dtc', '-@', '-I', 'dts', '-O', 'dtb',
                                                   '-i', src/DTS, '-o', base, pp])]:
            if sp.run(cmd, stderr=log).returncode:
                return {'error': stage}
    syms = set(sp.check_output(['fdtget', '-p', base, '/__symbols__'], text=True).split())
    test = sp.run(['fdtoverlay', '-i', base, '-o', out/'merged.dtb', BOARD],
                  capture_output=True, text=True)
    return {'labels': len(labels), 'missing': sorted(labels - syms),
            'applied': test.returncode == 0, 'details': test.stderr.strip(),
            'sha256': hashlib.sha256(base.read_bytes()).hexdigest()}


def reserved_block(path):
    text = path.read_text()
    start = text.index('\treserved_memory: reserved-memory {')
    end = text.index('\n\t};', start) + len('\n\t};')
    block = text[start:end]
    assert block.count('{') == block.count('}') and 'pstore_reserved:' in block
    return block


def board54(labels):
    # Use the untouched 4.14 board RAM map from the pinned public source.
    # Keep firmware, GPU/CPU performance and recovery outside this experiment.
    src = Path('linux-5.4')
    parts = Path(__file__).parent
    mach = src/DTS/'ums512-mach.dtsi'
    stem = src/DTS/'dxj5-probe.dts'
    stem.write_text('#include "ums512.dts"\n' + (parts/'dxj5-labels.dtsi').read_text())
    results = {'labels-only': probe(src, stem.stem, 'labels-only', labels)}
    machine = mach.read_text()
    try:
        mach.write_text(machine.replace(reserved_block(mach),
                        reserved_block(Path('linux-4.14')/DTS/mach.name)))
        stem.write_text(stem.read_text() + '\n' + (parts/'dxj5-memory.dtsi').read_text())
        results['dxj5-lab'] = probe(src, stem.stem, 'dxj5-lab', labels)
    finally:
        mach.write_text(machine)
        stem.unlink()
    for name, item in results.items():
        if not item.get('applied'):
            print((OUT/name/'compile.log').read_text()[-2200:], item)
            raise RuntimeError(name)
    return results


def read(tree, path, key, fmt='x'):
    return sp.check_output(['fdtget', '-t', fmt, OUT/tree/'merged.dtb', path, key], text=True).strip()


def ranges(tree):
    parent = '/reserved-memory'
    children = sp.check_output(['fdtget', '-l', OUT/tree/'merged.dtb', parent], text=True).split()
    data = {}
    for name in children:
        hi, lo, shi, slo = (int(n, 16) for n in read(tree, parent+'/'+name, 'reg').split())
        start = (hi << 32) | lo
        data[name] = (start, start + (shi << 32) + slo)
    return data


def collisions(data):
    return [[a, b] for a in data for b in data if a < b and
            max(data[a][0], data[b][0]) < min(data[a][1], data[b][1])]


def check_board():
    ref, lab = '4.14', 'dxj5-lab'
    expected = ranges(ref)
    aligned = ranges(lab)
    # Also compare against the control. Its own writeback and rebootescrow
    # ranges intersect. Never treat an exact match as a usable memory map.
    assert len(expected) == 23 and expected == aligned
    baseline = collisions(expected)
    remaining = collisions(aligned)
    assert remaining == baseline
    assert len(collisions(ranges('labels-only'))) > len(remaining)
    for path, prop, fmt in [('/firmware/android/vbmeta', 'parts', 's'),
                            ('/audio-mem-mgr', 'sprd,ddr32-dma', 'x'),
                            ('/reserved-memory/ramoops@fff80000', 'reg', 'x')]:
        assert read(ref, path, prop, fmt) == read(lab, path, prop, fmt)
    assert read(lab, '/sipc-virt/core@5', 'sprd,smem-info') == read(
        ref, '/sprd-sipc/sipc@87800000', 'sprd,smem-info')
    for n in (0, 1):
        path = f'/soc/aon/topdvfsctrl@322a0000/dvfs-dcdc-cpu{n}-supply'
        for key in ('voltage-up-delay', 'voltage-down-delay', 'voltage-grade', 'chnl-in-i2c'):
            assert read(ref, path, key) == read(lab, path, key)
    for a, b in remaining:
        start = max(aligned[a][0], aligned[b][0])
        stop = min(aligned[a][1], aligned[b][1])
        print(f'::warning::UNRESOLVED {a} and {b} overlap by {stop-start} bytes at {start:#x}')
    return dict(labels_only_overlap=collisions(ranges('labels-only')),
                reference_overlap=baseline, fixed_regions=len(aligned),
                aligned_overlap=remaining, matches_reference=True,
                memory_clear=not remaining, runtime_tested=False, flashable=False)


def main():
    OUT.mkdir(exist_ok=True)
    labels = extract_board()
    assert len(labels) == 59
    report = {}
    for version, (repo, ref, stem, config) in SOURCES.items():
        print('Checking', repo, ref, flush=True)
        src = fetch(version, repo, ref)
        for board, name in [(stem, version)] + ([('ums512-base', '5.15-base')] if version == '5.15' else []):
            result = probe(src, board, name, labels)
            if 'error' in result:
                print((OUT/name/'compile.log').read_text()[-2200:])
            result.update(source=repo, ref=ref, dts=board, config=config)
            cfg = (src/'arch/arm64/configs'/config).read_text().splitlines()
            result['defaults'] = [l for l in cfg if l.startswith(('CONFIG_ARM_SPRD_', 'CONFIG_TRUSTY=',
                'CONFIG_SPRD_THERMAL=', 'CONFIG_MMC_SDHCI_SPRD=', 'CONFIG_SPRD_UMS512_CLK=',
                'CONFIG_SPRD_SHARKL5PRO_CLK=', 'CONFIG_LRU_GEN=', 'CONFIG_SCHED_WALT=',
                'CONFIG_ZRAM=', 'CONFIG_DM_DEFAULT_KEY=', 'CONFIG_FS_ENCRYPTION=', 'CONFIG_KSU='))]
            result['cpu7_masked'] = 'set_cpu_possible(7, false)' in (src/'arch/arm64/kernel/smp.c').read_text()
            report[name] = result
            print(name, result, flush=True)
            (OUT/'result.json').write_text(json.dumps(report, indent=2) + '\n')
    assert report['4.14']['applied'] and not report['4.14']['missing']
    assert all('error' not in v for v in report.values()), 'compile failure, see logs'
    experiment = board54(labels)
    experiment['memory'] = check_board()
    (OUT/'experiment.json').write_text(json.dumps(experiment, indent=2) + '\n')
    print(experiment)
    print('Completed device-tree tests. This does not establish bootability.')


if __name__ == '__main__':
    main()
