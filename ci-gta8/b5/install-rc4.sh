#!/system/bin/sh
# SPDX-License-Identifier: Apache-2.0
# Limit the recovery-only update to the measured DXJ5 RC2 device.
PATH=/system/bin
export PATH
case "$1" in
  before) expected=cf04f023add70546e373e1f82c6843310101fc67f447dd088fdf391a0a01e407 ;;
  after) expected=@RC4_SHA256@ ;;
  *) exit 1 ;;
esac
path=/dev/block/by-name/recovery
[ -b "$path" ] && [ "$(readlink -f "$path")" = /dev/block/mmcblk0p41 ] || exit 2
[ "$(blockdev --getsize64 "$path")" = 67108864 ] || exit 3
[ "$(sha256sum "$path" | cut -c 1-64)" = "$expected" ] || exit 4
if [ "$1" = before ]; then
    [ "$(blockdev --getro "$path")" = 0 ] || exit 5
    [ "$(sha256sum /dev/block/by-name/boot | cut -c 1-64)" = 63ccdbb5e255d29e866c8c02164108212cb1e3b3f53e94a780c806e7622d26bd ] || exit 6
    [ "$(head -c 12288 /dev/block/by-name/vbmeta | sha256sum | cut -c 1-64)" = 390ba96a5c38bdec54dea43ed3ddb927b32ef6ba40172745e54654a6ba75b378 ] || exit 7
fi
exit 0
