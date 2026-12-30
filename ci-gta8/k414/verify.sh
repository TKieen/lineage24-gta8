#!/system/bin/sh
# SPDX-License-Identifier: Apache-2.0
PATH=/system/bin
export PATH
fail_boot() { echo "STOP $1" > /tmp/k414-error; exit 1; }
p=/dev/block/by-name/boot
v=/dev/block/by-name/vbmeta
[ "$(getprop ro.bootloader)" = X205XXS5DXJ5 ] || fail_boot firmware
[ "$(getprop ro.product.vendor.model)" = SM-X205 ] || fail_boot model
[ "$(getprop ro.bootmode)" = recovery ] || fail_boot mode
[ "$(sha256sum /system/etc/init/hw/init.rc | cut -c 1-64)" = ffe90cb570b1989d2c25291949f1aee183fcd7df0ceb37274ca5262e4c7b5f24 ] || fail_boot RC4
[ -b "$p" ] && [ "$(readlink -f "$p")" = /dev/block/mmcblk0p40 ] || fail_boot map
[ "$(blockdev --getsize64 "$p")" = 67108864 ] || fail_boot size
[ "$(readlink -f "$v")" = /dev/block/mmcblk0p26 ] || fail_boot vbmeta
root_hash=$(head -c 12288 "$v" | sha256sum | cut -c 1-64)
case "$root_hash" in
    d5eb8b193a23249651a56b42413f48e131388772083f0f306db6b3755c9df49a) ;; # NikGapps Core 17, r3c
    f74646e46335373c3ba455838f2052d4ea9bd2004d11770208510172d49cdfb1|9e45411a04ee65f10020007af92d26db9902cc85d6914fc3814bd28406e451dd) ;;
    *) fail_boot root_hash ;;
esac
actual=$(sha256sum "$p" | cut -c 1-64)
case "$1" in
    before)
        [ "$(blockdev --getro "$p")" = 0 ] || fail_boot locked
        [ "$actual" != @TARGET@ ] || fail_boot already_installed
        @PREREQUISITE@
        echo "$root_hash" > /tmp/k414-previous || fail_boot staging
        ;;
    after)
        [ "$actual" = @TARGET@ ] || fail_boot readback
        [ "$root_hash" = "$(cat /tmp/k414-previous)" ] || fail_boot changed
        echo "$actual" > /tmp/k414-@NAME@-verified || fail_boot marker
        ;;
    *) fail_boot arguments ;;
esac
exit 0
