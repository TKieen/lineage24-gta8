#!/system/bin/sh
# SPDX-License-Identifier: Apache-2.0
# Gate a single B5 boot image update and verify its entire readback.
PATH=/system/bin
export PATH
case "$1" in
  before) expected=63ccdbb5e255d29e866c8c02164108212cb1e3b3f53e94a780c806e7622d26bd ;;
  after) expected=@BOOT_SHA256@ ;;
  *) exit 1 ;;
esac
p=/dev/block/by-name/boot
[ -b "$p" ] && [ "$(readlink -f "$p")" = /dev/block/mmcblk0p40 ] || exit 2
[ "$(blockdev --getsize64 "$p")" = 67108864 ] || exit 3
[ "$(sha256sum "$p" | cut -c 1-64)" = "$expected" ] || exit 4
[ "$(head -c 12288 /dev/block/by-name/vbmeta | sha256sum | cut -c 1-64)" = 390ba96a5c38bdec54dea43ed3ddb927b32ef6ba40172745e54654a6ba75b378 ] || exit 5
if [ "$1" = before ]; then
    [ "$(blockdev --getro "$p")" = 0 ] || exit 6
    [ "$(sha256sum /system/etc/init/hw/init.rc | cut -c 1-64)" = ffe90cb570b1989d2c25291949f1aee183fcd7df0ceb37274ca5262e4c7b5f24 ] || exit 7
fi
exit 0
