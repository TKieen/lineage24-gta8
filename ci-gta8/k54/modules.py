# SPDX-License-Identifier: GPL-2.0
"""Use 5.4 module sources and the same build graph and modpost as the Image."""
from pathlib import Path

camera = ['core','sensor','cpp','power','mmdvfs','vdsp',
          'flash/flash_drv','flash/sc2703s','flash/ocp8137']
sound = ['sprd_audio/'+p for p in ('agdsp_access','audiocpboot','audiodspdump','audiodvfs',
        'audiomem','audiopipe','audiosipc','mcdt/mcdt_r1p0','saudio')]
sound += ['sprd/'+p for p in ('codec/dummy-codec','codec/sprd/sc2730/codec',
          'codec/sprd/sc2730/power','codec/sprd/sc2730/power_dev','dai/sprd_dai',
          'dai/i2s','dai/vaudio','dai/vbc/v4/fe_dai','dai/vbc/v4/vbc_dai',
          'machine/sprd_card','platform/compr_2stage_dma','platform/dmaengine_2stage_pcm',
          'platform/dmaengine_pcm','platform/platform_routing')]
modules = ['common/camera/'+p for p in camera]
modules += ['kernel5.4/audio_driver/'+p for p in sound]
modules += ['kernel5.4/'+p for p in ('wcn/bluetooth/driver','wcn/fm/driver',
            'video/sprd-jpg','video/sprd-vsp','video/sprd-vsp-power')]


def add_modules():
    root = Path('kernel_modules')
    for item in modules:
        path = root/item/'Kbuild'
        # Vendor Kbuild was written with an absolute KBUILD_EXTMOD path.
        text = path.read_text().replace('$(src)', '$(srctree)/$(src)')
        path.write_text(text)
    (root/'Kbuild').write_text(''.join('obj-y += '+item+'/\n' for item in modules))
    with Path('Makefile').open('r') as f:
        mk = f.read()
    marker = 'drivers-y\t:='
    assert marker in mk
    (Path('Makefile')).write_text(mk.replace(marker,marker+' kernel_modules/ ',1))
