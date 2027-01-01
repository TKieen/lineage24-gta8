#!/bin/bash
# SPDX-License-Identifier: GPL-2.0
set -euo pipefail
base=$PWD
export CCACHE_DIR=$base/.ccache CCACHE_MAXSIZE=520M CCACHE_COMPILERCHECK=content
export PATH="/usr/lib/llvm-14/bin:$PATH"
export ARCH=arm64 CROSS_COMPILE=aarch64-linux-gnu- CLANG_TRIPLE=aarch64-linux-gnu-
export BSP_BUILD_FAMILY=sharkl5Pro BSP_BUILD_ANDROID_OS=y
export BSP_KERNEL_VERSION=kernel5.4 BSP_KERNEL_DEFCONFIG=sprd_sharkl5Pro_defconfig
export BSP_BOARD_UNISOC_WCN_SOCKET=sdio BSP_BOARD_CAMERA_MODULE_ISP_VERSION=isp2.6
export BSP_BOARD_CAMERA_MODULE_CSI_VERSION=receiver_r3p1 BSP_BOARD_CAMERA_MODULE_DVFS=sharkl5pro
export BSP_BOARD_CAMERA_MODULE_ISP_ADAPT_VERSION=sharkl5pro BSP_BOARD_CAMERA_MODULE_CPP_VERSION=lite_r6p0
export BSP_BOARD_PRODUCT_USING_VDSP=sharkl5pro BSP_BOARD_CAMERA_PRODECT_NAME=ums512
export KBUILD_BUILD_USER=gta8 KBUILD_BUILD_HOST=dxj5 KBUILD_BUILD_VERSION=1
export KBUILD_BUILD_TIMESTAMP="2027-01-01 00:00:00 UTC"
args=(O="$base/obj" LLVM=1 LLVM_IAS=1 CC="ccache clang" HOSTCC=clang
      KCFLAGS="-D__ANDROID_COMMON_KERNEL__ -Wno-error" LOCALVERSION=-gta8-dxj5-lab)
if [[ "$1" == prepare ]]; then
    mkdir log
    sudo apt-get update -qq
    sudo apt-get install -qq -y --no-install-recommends clang-14 llvm-14 lld-14 ccache gcc-aarch64-linux-gnu libelf-dev libssl-dev zip libncurses-dev bison flex bc kmod device-tree-compiler > log/deps.log
    clang --version
    sha=ead7c4e34de9a1465cb9badd7e0cf56691800b16
    git init -q linux
    git -C linux fetch -q --depth 1 --no-recurse-submodules https://github.com/marohinmark/kernel_ums512_5.4.git "$sha"
    git -C linux checkout -q --detach FETCH_HEAD
    test "$(git -C linux rev-parse HEAD)" = "$sha"
    git init -q linux-4.14
    git -C linux-4.14 remote add origin https://github.com/ismail-demirbas/TabA8-Extended-Kernel.git
    git -C linux-4.14 sparse-checkout set --cone arch/arm64/boot/dts/sprd drivers/cpufreq drivers/input/touchscreen/Tab_A8/hxchipset drivers/sprd_modules/mali_gondul drivers/regulator drivers/power/supply sound/soc/codecs/aw882xx
    git -C linux-4.14 fetch -q --depth=1 --no-recurse-submodules --filter=blob:none origin 5772903422b1624ee1d53c1c0704445d995a77c9
    git -C linux-4.14 checkout -q --detach FETCH_HEAD
    cd linux
    python3 ../ci-gta8/k54/prepare.py
    make "${args[@]}" sprd_sharkl5Pro_defconfig 2>&1 | tee ../log/config.log
    cp ../obj/.config ../log/kernel.config
    cd "$base"
    python3 ci-gta8/k54/testdt.py
    grep -E '^CONFIG_(LTO|CFI|SPRD_|MMC_SDHCI_SPRD|TRUSTY|ARM_SPRD|CPU_FREQ|THERMAL|SECURITY_SELINUX|DRM_SPRD|TOUCHSCREEN_HIMAX)' obj/.config
    exit
fi
cd linux
jobs=$(nproc)
ccache -z
rc=0
if [[ "$1" == drivers ]]; then
    make "${args[@]}" -j"$jobs" -k drivers/power/supply/sgm4154x_charger.o drivers/power/supply/battery_id_via_adc.o drivers/power/supply/sc27xx_fuel_gauge_core.o drivers/power/supply/sprd_battery_info.o drivers/power/supply/charger-manager.o drivers/usb/musb/musb_sprd.o 2>&1 | tee ../log/power.log | awk '/error:|fatal:|No rule/ {print;fflush()}'
    make "${args[@]}" -j"$jobs" -k kernel_modules/ 2>&1 | tee ../log/multimedia.log | awk '/error:|fatal:|No rule/ || NR%100==0 {print;fflush()}' || rc=$?
    grep -q 'kernel_modules/common/camera/core/' ../log/multimedia.log || test -e ../obj/kernel_modules/common/camera/core/sprd_camera.o || rc=1
    make "${args[@]}" -j"$jobs" -k drivers/cpufreq/ drivers/gpu/dxj5_mali/ drivers/input/touchscreen/hxchipset/ drivers/gpu/drm/sprd/ drivers/thermal/ drivers/mmc/host/ kernel_modules/ drivers/staging/android/ion/ sound/soc/codecs/ drivers/power/supply/ drivers/regulator/ 2>&1 | tee ../log/drivers.log | awk '/error:|fatal:|No rule/ || NR%200==0 {print;fflush()}'
    exit "$rc"
fi
make "${args[@]}" -j"$jobs" -k Image modules 2>&1 | tee ../log/build.log | awk '/error:|fatal:|No rule|undefined symbol/ || NR%400==0 {print;fflush()}' || rc=$?
ccache -s
if ((rc)); then
    if test -s ../obj/vmlinux.o; then
        llvm-nm -u ../obj/vmlinux.o > ../log/unresolved.txt || true
    fi
    if test -s ../obj/modules.order; then cp ../obj/modules.order ../log/; fi
    grep -m60 -E 'error:|fatal:|No rule|undefined|not found|killed|Error [12]|ERROR:' ../log/build.log || true
    tail -n20 ../log/build.log
    exit "$rc"
fi
cd "$base"
mkdir -p dist
make -C linux "${args[@]}" INSTALL_MOD_PATH="$base/mods" INSTALL_MOD_STRIP=1 modules_install
cp obj/arch/arm64/boot/Image obj/System.map obj/Module.symvers log/kernel.config dist/
cp out/sm-x205/reference.dtb dist/ums512.dtb
cp log/board.json dist/
tar -C mods -czf dist/modules.tar.gz --exclude=source --exclude=build lib
cd dist
sha256sum * > SHA256SUMS
cat SHA256SUMS
