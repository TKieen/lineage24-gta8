# SPDX-License-Identifier: GPL-2.0
from pathlib import Path
import re

cfg = Path('arch/arm64/configs/sprd_sharkl5Pro_defconfig')
text = cfg.read_text()
builtins = set("""
SPRD_SIP_FW ZSMALLOC ZRAM SPRD_UID SPRD_SOCID
I2C_SPRD I2C_SPRD_HW SPI_SPRD SPI_SPRD_ADI PINCTRL_SPRD PINCTRL_SPRD_SHARKL5PRO
GPIO_EIC_SPRD GPIO_PMIC_EIC_SPRD GPIO_SPRD POWER_RESET_SC27XX MFD_SC27XX_PMIC
REGULATOR_SC2730 MMC_SDHCI_SPRD MMC_SWCQ MMC_HSQ SPRD_COMMON_CLK SPRD_UMS512_CLK
HWSPINLOCK_SPRD SPRD_PMIC_SYSCON SPRD_DMA DMA_VIRTUAL_CHANNELS SC27XX_EFUSE SPRD_EFUSE
TRUSTY TRUSTY_LOG TRUSTY_VIRTIO TRUSTY_VIRTIO_IPC SPRD_TSHM
SPRD_THERMAL SPRD_SOC_THERMAL SPRD_CPU_COOLING SPRD_GPU_COOLING_DEVICE SC27XX_TSENSOR_THERMAL
SC27XX_ADC IIO_KFIFO_BUF PWM_SPRD BACKLIGHT_PWM UNISOC_MAILBOX UNISOC_IOMMU SPRD_IOMMU
""".split())
for key in builtins:
    text = text.replace('CONFIG_'+key+'=m', 'CONFIG_'+key+'=y')
for key in 'LOCALVERSION_AUTO DEBUG_INFO LTO LTO_CLANG CFI_CLANG CFI_CLANG_SHADOW'.split():
    text = text.replace(f'CONFIG_{key}=y', f'# CONFIG_{key} is not set')
text = text.replace('# CONFIG_LTO_NONE is not set','CONFIG_LTO_NONE=y')
from board import board
from drivers import migrate_cpu, migrate_gpu, migrate_himax, peripherals
from modules import add_modules
add_modules()
migrate_cpu()
migrate_gpu()
migrate_himax()
from power import power
power()
peripherals()
board()

def setting(name, val):
    global text
    text = re.sub(r'^((# )?CONFIG_' + name + r'(=.+| is not set))\n', '', text, flags=re.M)
    text += ('CONFIG_' + name + '=' + val if val != 'n' else '# CONFIG_'+name+' is not set') + '\n'

for key in 'ARM_SPRD_CPUFREQ_V2 ARM_SPRD_CPUFREQ_PUBLIC ARM_SPRD_SW_CPUFREQ'.split():
    setting(key,'n')
for key in '''ARM_SPRD_GTA8_CPUFREQ DRM_SPRD DRM_SPRD_DPU0 DRM_SPRD_DSI
DRM_SPRD_GSP SPRD_DISP_PM_DOMAIN_SHARKL3 SPRD_TOP_DVFS_DEVFREQ DVFS_APSYS_SPRD ION_SPRD
TOUCHSCREEN_HIMAX_CHIPSET TOUCHSCREEN_HIMAX_COMMON TOUCHSCREEN_HIMAX_INCELL
TOUCHSCREEN_HIMAX_IC_HX83102 TOUCHSCREEN_HIMAX_INSPECT TOUCHSCREEN_HIMAX_DEBUG
HIMAX_SUPPORT_KERNEL_419 USB_MUSB_HDRC USB_MUSB_SPRD USB_SPRD_DMA
SPRD_SHARKL5PRO_USB2_PHY USB_SC27XX_TYPEC SPRD_SYSTIMER
SPRD_SIPC UNISOC_SIPC_VIRT_BUS UNISOC_MODEM_LOADER
CHARGER_MANAGER CHARGER_BQ25890 FUEL_GAUGE_SC27XX FAST_CHARGER_SC27XX RTC_DRV_SC27XX'''.split():
    setting(key,'y')
setting('HYBRIDSWAP','n')
setting('TOUCHSCREEN_OMNIVISION_TCM','n')
setting('TOUCHSCREEN_OMNIVISION_TCM_I2C','n')
for name in 'OPLUS_CHG TOUCHSCREEN_FTS TOUCHSCREEN_FOCALTECH_SPI TOUCHSCREEN_CHIPONE'.split():
    setting(name,'n')
setting('SPRD_POWER_DEBUG','y')
pk = Path('drivers/power/supply/Kconfig')
with pk.open('a') as f:
    f.write('\nconfig TARGET_UMS512_1H10\n\tbool\n\tdefault y\n')
mk=Path('drivers/block/zram/Makefile')
mk.write_text(mk.read_text().replace('obj-$(CONFIG_ZRAM)      += hybridswap/', 'obj-$(CONFIG_HYBRIDSWAP) += hybridswap/'))
cfg.write_text(text)
