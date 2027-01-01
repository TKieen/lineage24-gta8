# SPDX-License-Identifier: GPL-2.0
"""Use 5.4 module sources and the same build graph and modpost as the Image."""
from pathlib import Path

camera = ['core','sensor','cpp','power','mmdvfs',
          'flash/flash_drv','flash/sc2703s','flash/ocp8137']
sound = ['sprd_audio/'+p for p in ('agdsp_access','audiocpboot','audiodspdump','audiodvfs',
        'audiomem','audiopipe','audiosipc','mcdt/mcdt_r1p0','saudio')]
sound += ['sprd/'+p for p in ('codec/dummy-codec','codec/sprd/sc2730/codec',
          'codec/sprd/sc2730/power','codec/sprd/sc2730/power_dev','dai/sprd_dai',
          'dai/i2s','dai/vaudio','dai/vbc/v4/fe_dai','dai/vbc/v4/vbc_dai',
          'machine/sprd_card','machine/i2s_card','platform/compr_2stage_dma',
          'platform/dmaengine_pcm','platform/platform_routing')]
modules = ['common/camera/'+p for p in camera]
modules += ['kernel5.4/audio_driver/'+p for p in sound]
modules += ['kernel5.4/'+p for p in ('wcn/bluetooth/driver','wcn/fm/driver',
            'video/sprd-jpg','video/sprd-vsp','video/sprd-vsp-power','npu/vdsp')]


def add_modules():
    root = Path('kernel_modules')
    # Do not register sensors with the Realme-specific factory inventory.
    shub = Path('drivers/iio/sprd_hub_new/shub_core.c')
    t = shub.read_text()
    assert t.count('get_sensor_info(&sensor->sensor_pdev->dev);') == 1
    shub.write_text(t.replace('get_sensor_info(&sensor->sensor_pdev->dev);',
        'if (IS_ENABLED(CONFIG_HQ_HARDWARE_INFO))\n\t\tget_sensor_info(&sensor->sensor_pdev->dev);'))
    # The Samsung audio DAI links drive four AW882xx devices directly.
    # Remove donor-only SIA81xx registration, not the standard codec path.
    audio_dir = root/'kernel5.4/audio_driver/sprd'
    card = audio_dir/'machine/sprd_card'
    hook = card/'sprd-asoc-card-utils-hook.c'
    t = hook.read_text()
    t = t[:t.index('extern int sipa_audio_power_scene_set')] + t[t.index('static struct sprd_asoc_ext_hook_map ext_hook_arr[]'):]
    hook.write_text(t.replace('{"general_speaker", hook_general_spk_for_sia8xx, !EN_LEVEL},',''))
    p = card/'vbc-rxpx-codec-sc27xx.c'
    t = p.read_text()
    t = t[:t.index('ret = soc_aux_init_only_sia81xx(pdev, card);')] + t[t.index('ret = asoc_sprd_register_card(&pdev->dev, card);'):]
    p.write_text(t.replace('extern int soc_aux_init_only_sia81xx(struct platform_device *pdev, struct snd_soc_card *card);',''))
    # Keep headset jack reporting. HX83102 has no vendor headset-mode hook.
    p = audio_dir/'codec/sprd/sc2730/codec/sprd-headset-sc2730.c'
    t = p.read_text().replace('extern void tp_headset_status_switch(int status);','')
    p.write_text(t.replace('tp_headset_status_switch(1);','').replace('tp_headset_status_switch(0);',''))
    sensor = root/'common/camera/sensor/sprd_sensor_core.c'
    t = sensor.read_text().replace('../../../../../bsp/kernel5.4/kernel5.4/include/linux/hardware_info.h',
                                   'linux/hardware_info.h')
    # Huaqin's separate factory inventory is absent from this device.
    t = t.replace('\t\t\tget_hardware_info_data(', '\t\t\tif (IS_ENABLED(CONFIG_HQ_HARDWARE_INFO))\n\t\t\t\tget_hardware_info_data(')
    sensor.write_text(t)
    for item in modules:
        path = root/item/'Kbuild'
        # Vendor Kbuild was written with an absolute KBUILD_EXTMOD path.
        text = path.read_text().replace('$(src)', '$(srctree)/$(src)')
        if 'audio_driver' in item:
            if item.endswith(('/dai/i2s','/machine/i2s_card')):
                text += '\nccflags-y += -DCONFIG_SND_SOC_UNISOC_I2S\n'
            audio = '$(srctree)/kernel_modules/kernel5.4/audio_driver/'
            for inc in ('sprd/platform/dmaengine_pcm','sprd_audio/agdsp_access',
                        'sprd_audio/audiosipc','sprd/include','sprd_audio/mcdt'):
                text += '\nccflags-y += -I'+audio+inc+'\n'
        path.write_text(text)
    (root/'Kbuild').write_text(''.join('obj-y += '+item+'/\n' for item in modules))
    with Path('Makefile').open('r') as f:
        mk = f.read()
    marker = 'drivers-y\t:='
    assert marker in mk
    (Path('Makefile')).write_text(mk.replace(marker,marker+' kernel_modules/ ',1))
