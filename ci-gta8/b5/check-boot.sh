#!/system/bin/sh
# SPDX-License-Identifier: Apache-2.0
# Read public firmware and selected kernel messages. No mounts or persistent output.
PATH=/system/bin
export PATH
export LC_ALL=C
exec > /tmp/gta8-boot-report
check_image() {
    name=$1
    dev=$2
    span=$3
    expected=$4
    size=$(blockdev --getsize64 "$dev" 2>/dev/null) || size=unavailable
    digest=$(head -c "$span" "$dev" 2>/dev/null | sha256sum | cut -c 1-64)
    case "$digest" in
        "$expected") result=match ;;
        ''|e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855) result=unreadable ;;
        *) result="different $(echo "$digest" | cut -c 1-12)" ;;
    esac
    echo "$name: $size / $result"
}
echo "DXJ5 boot report - size / SHA256 comparison"
b=/dev/block/by-name
m=/dev/block/mapper
check_image boot "$b/boot" 67108864 63ccdbb5e255d29e866c8c02164108212cb1e3b3f53e94a780c806e7622d26bd
check_image vbmeta-12K "$b/vbmeta" 12288 390ba96a5c38bdec54dea43ed3ddb927b32ef6ba40172745e54654a6ba75b378
check_image recovery-RC2 "$b/recovery" 67108864 cf04f023add70546e373e1f82c6843310101fc67f447dd088fdf391a0a01e407
check_image system-4K "$m/system" 4096 61d459ed780278d18a6465d8f9afcf984a4032a17ae90080945983467aacaa2b
check_image vendor-4K "$m/vendor" 4096 585b31f9e6d419a446f94eb00c05f60b8dcdb8665a4fa2b5f72dbb6cabc94440
check_image product-4K "$m/product" 4096 75ee87c43920ae830cb7b817e0e80b6e2d468dc1a3f3a70b37c7e0ea5fb2b240
check_image system_ext-4K "$m/system_ext" 4096 6be6ee5b3441f8ec40a079cae4bd355d2199ee0fcd4fe4137298b6798a6241ca
echo "Recovery reason: $(getprop ro.boot.bootreason | cut -c 1-45)"
# Filter locally. Never copy a complete log or a kernel command line into the report.
for previous in /sys/fs/pstore/console-ramoops-0 /sys/fs/pstore/console-ramoops /proc/last_kmsg /sys/fs/pstore/dmesg-ramoops-0; do
    if ! head -c 1 "$previous" >/dev/null 2>&1; then continue; fi
    echo "Previous log: $previous"
    strings "$previous" 2>/dev/null |
        grep -iE 'kernel panic|unable to handle kernel|unable to mount|failed to mount|first stage mount|failed to (load|read|open|set up|verify|create|map).*([ /]system|vbmeta|avb|vendor|verity|super|metadata|policy)|init:.*(fatal|reboot|aborting|critical process|not found|unable to start)|dm-verity.*(corrupt|fail|error)|EXT4-fs error|watchdog.*(bark|bite|lockup)|panic - not syncing|SELinux:.*(failed|invalid)|fs_mgr.*(failed|error)|libfs_avb.*(fail|error)' |
        grep -ivE 'serial|imei|meid|cmdline|command line|androidboot\.|key=|/data/|token|password|deviceid|fingerprint|address=' |
        sed -E 's/[0-9A-Fa-f]{12,}/[id]/g; s/^[^]]*] *//' | cut -c 1-130 | tail -n 8
    exit 0
done
echo "No previous kernel log readable from recovery."
exit 0
