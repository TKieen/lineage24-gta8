#!/system/bin/sh
# SPDX-License-Identifier: Apache-2.0
PATH=/system/bin
export PATH
exec >/tmp/gta8-product-status
stop_update() { echo "STOP $1"; exit 1; }
read_full() { sha256sum "$1" 2>/dev/null | cut -c 1-64; }
read_root() { head -c 12288 /dev/block/by-name/vbmeta 2>/dev/null | sha256sum | cut -c 1-64; }
b=/dev/block/by-name
p=$2
case "$p" in /dev/block/dm-[0-9]*) ;; *) stop_update "mapper path" ;; esac
[ "$1" != ready ] || sleep 1
[ -b "$p" ] && [ "$(blockdev --getsize64 "$p")" = 2120019968 ] || stop_update "product size"
[ "$(readlink -f /dev/block/mapper/product)" = "$p" ] || stop_update "product mapping"
[ "$(readlink -f "$b/vbmeta")" = /dev/block/mmcblk0p26 ] || stop_update "vbmeta mapping"
[ "$(blockdev --getsize64 "$b/vbmeta")" = 1048576 ] || stop_update "vbmeta size"
[ -r /proc/mounts ] || stop_update "mount list"
if grep -qE "^($p|/dev/block/mapper/product) | /product " /proc/mounts; then stop_update "product mounted"; fi
case "$1" in
    check)
        [ "$(getprop ro.bootmode)" = recovery ] || stop_update "recovery mode"
        [ "$(read_full /system/etc/init/hw/init.rc)" = ffe90cb570b1989d2c25291949f1aee183fcd7df0ceb37274ca5262e4c7b5f24 ] || stop_update "RC4"
        case "$(read_full "$b/boot")" in
            b46d8847275aaa3ec2afd4c8a8f72e04cb265fa4f013fbd364862adf04bf53e5|ef1beecaaf044667b53569e4805a9c16d498b8e892dda4da10dfe101915b7285|70f075482a4b10dd9d67afbfa6d2a14033c926f3d7f823de72eb17486ba45d5d) ;;
            *) stop_update "unrecognized boot" ;;
        esac
        pair="$(read_root)/$(read_full "$p")"
        case "$pair" in
            @INPAIRS@) ;;
            *) stop_update "unexpected product and vbmeta pair" ;;
        esac
        echo "RC4 and r3c source verified"
        ;;
    ready)
        [ "$(blockdev --getro "$p")" = 0 ] && [ "$(blockdev --getro "$b/vbmeta")" = 0 ] || stop_update "read-only target"
        ;;
    installed)
        [ "$(read_full "$p")" = @NEWPRODUCT@ ] || stop_update "product readback"
        echo "Full product SHA-256 verified"
        ;;
    final)
        [ "$(read_root)" = @NEWROOT@ ] || stop_update "vbmeta readback"
        echo "Signed vbmeta SHA-256 verified"
        ;;
    *) stop_update "mode" ;;
esac
exit 0
