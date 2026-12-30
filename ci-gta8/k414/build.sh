#!/bin/bash
# SPDX-License-Identifier: GPL-2.0
set -euo pipefail
test "$PWD" = /work
export DEBIAN_FRONTEND=noninteractive
export LANG=C
apt-get -o Acquire::Retries=3 update -qq
apt-get install --no-install-recommends -y -qq ca-certificates make gcc g++ git bison flex bc libssl-dev libelf-dev libncurses-dev zlib1g-dev python3 kmod file libtinfo6 rsync cpio lz4 xz-utils zstd zip binutils-aarch64-linux-gnu device-tree-compiler > /tmp/install.log
apt-get install --no-install-recommends -y -qq pahole
pahole --version
mkdir /work/llvm
tar --zstd -xf neutron.tar.zst -C /work/llvm
export PATH="/work/llvm/bin:$PATH"
clang --version
clang --version | grep -q f42c87ba2c70219b1f4ad1f031a5b6a1ea6603fb
export CROSS_COMPILE=aarch64-linux-gnu- ARCH=arm64
export LLVM_OBJCOPY=llvm-objcopy
export BSP_BUILD_FAMILY=sharkl5Pro BSP_BUILD_ANDROID_OS=y
export KBUILD_BUILD_USER=gta8 KBUILD_BUILD_HOST=dxj5-lab
export KBUILD_BUILD_VERSION=1 LOCALVERSION=+
cd /work/linux
git config --global --add safe.directory /work/linux
git config --global --add safe.directory /work/linux/wireguard-linux-compat
sed -i '/^source "fs\/nomount\/Kconfig"$/d' fs/Kconfig
sed -i '/^obj-$(CONFIG_NOMOUNT) += nomount\/$/d' fs/Makefile
# The source includes a developer-local symlink, repeated four times in Kbuild.
wg=3d3c92b4711b42169137b2ddf42ed4382e2babdf
git init -q wireguard-linux-compat
git -C wireguard-linux-compat fetch --depth=1 https://github.com/WireGuard/wireguard-linux-compat.git "$wg"
git -C wireguard-linux-compat checkout -q --detach "$wg"
test -L net/wireguard
ln -sfn ../wireguard-linux-compat/src net/wireguard
for f in net/Kconfig net/Makefile; do
    awk '/wireguard/ && seen[$0]++ {next} {print}' "$f" > "$f.clean"
    mv "$f.clean" "$f"
done
sed -i '/^source "drivers\/kernelsu\/Kconfig"$/d' drivers/Kconfig
sed -i '/^obj-$(CONFIG_KSU) += kernelsu\/$/d' drivers/Makefile
export DTC_OVERLAY_TEST_EXT="$PWD/tools/mkdtimg/ufdt_apply_overlay"
export DTC_OVERLAY_VTS_EXT="$PWD/tools/mkdtimg/ufdt_verify_overlay_host"
python3 ../ci-gta8/k414/prepare.py "$PROFILE"
git diff --ignore-submodules=all --check -- drivers/cpufreq drivers/sprd_modules/mali_gondul arch/arm64/boot/dts/sprd arch/arm64/configs kernel/sched
git diff --ignore-submodules=all > /work/changes.patch
args=(O="$PWD/out" BSP_BUILD_DT_OVERLAY=y LLVM=1 ARCH=arm64 CLANG_TRIPLE=aarch64-linux-gnu-)
make "${args[@]}" gta8xx_eur_open_defconfig
grep -qx CONFIG_CPU_FREQ_GOV_WALT=y out/.config
if [[ "$PROFILE" == k3-schedutil || "$PROFILE" == k4-sustained ]]; then
    grep -qx CONFIG_CPU_FREQ_DEFAULT_GOV_SCHEDUTIL=y out/.config
    grep -qx CONFIG_SCHED_WALT=y out/.config
fi
! grep -qE '^CONFIG_(KSU|SUSFS).*=[ym]$' out/.config || exit 1
grep -qx CONFIG_SPRD_GPU_COOLING_DEVICE=y out/.config
for key in ARM_SPRD_HW_CPUFREQ ARM_SPRD_HW_CPUFREQ_NORMAL SPRD_CPU_COOLING_DEVICE THERMAL SPRD_THERMAL; do
    grep -qx "CONFIG_$key=y" out/.config
done
jobs=$(nproc)
echo "Using $jobs CPUs"
if ! make "${args[@]}" KBUILD_SYMTYPES=1 -k -j"$jobs" Image dtbs 2>&1 | tee /work/build.log | awk '/error:|fatal:|Error [0-9]|not found/ || NR%350==0 {print;fflush()}'; then
    grep -m 30 -E 'error:|fatal:|No rule|Error [0-9]|undefined|not found|killed' /work/build.log || true
    tail -n 38 /work/build.log
    exit 1
fi
mkdir /work/export
cp out/arch/arm64/boot/Image out/arch/arm64/boot/dts/sprd/ums512.dtb out/System.map /work/changes.patch /work/export/
test -s /work/export/Image
cp out/.config /work/export/kernel.config
cat out/include/config/kernel.release
cd /work/export
printf '%s\n' "$PROFILE" > profile
for c in 0 1; do fdtget -t u ums512.dtb /cpufreq-clus$c operating-points-T618; done
sha256sum * > checksums.sha256
cat checksums.sha256
zip -q /work/k414.zip *
sha256sum /work/k414.zip
