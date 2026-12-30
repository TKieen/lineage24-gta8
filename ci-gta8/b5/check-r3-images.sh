#!/system/bin/sh
# SPDX-License-Identifier: Apache-2.0
# Only read public system images and selected kernel status. Never mount a volume.
PATH=/system/bin
export PATH
export LC_ALL=C
exec > /tmp/gta8-images-result
image_digest() {
    name=$1
    path=$2
    count=$3
    expected=$4
    size=$(blockdev --getsize64 "$path" 2>/dev/null) || size=unavailable
    if [ "$size" = unavailable ]; then echo "$name: no size"; return; fi
    if [ "$size" != "$count" ] && [ "$name" != vbmeta-12K ]; then
        echo "$name: unexpected size $size"
        return
    fi
    sum=$(head -c "$count" "$path" 2>/dev/null | sha256sum | cut -c 1-64)
    case "$sum" in
        "$expected") echo "$name: match" ;;
        ''|e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855) echo "$name: unreadable" ;;
        *) echo "$name: SHA256 $sum" ;;
    esac
    if [ "$sum" != "$expected" ]; then
        case "$name" in
            vendor) last=247466; first=181680; want=7a0bbf1c2fcd5cafea40f4814d9f09002939d240df06d08bfd86df1bb3ed399d ;;
            system_ext) last=237190; first=171582; want=f6fcb221c50d76c839d8d05581a2d2faa10b906386b0461a67a14a09623fe1fe ;;
            *) return ;;
        esac
        used=$({ dd if="$path" bs=4096 count="$first" 2>/dev/null
                 dd if="$path" bs=4096 skip=228864 count=1027 2>/dev/null
                 dd if="$path" bs=4096 skip="$last" 2>/dev/null; } | sha256sum | cut -c 1-64)
        if [ "$used" = "$want" ]; then
            echo "$name: non-discard blocks match"
        else
            echo "$name: non-discard blocks differ or unreadable"
        fi
    fi
}
echo "DXJ5 r3 - full readback"
b=/dev/block/by-name
m=/dev/block/mapper
image_digest boot "$b/boot" 67108864 63ccdbb5e255d29e866c8c02164108212cb1e3b3f53e94a780c806e7622d26bd
image_digest vbmeta-12K "$b/vbmeta" 12288 390ba96a5c38bdec54dea43ed3ddb927b32ef6ba40172745e54654a6ba75b378
image_digest recovery "$b/recovery" 67108864 cf04f023add70546e373e1f82c6843310101fc67f447dd088fdf391a0a01e407
image_digest system "$m/system" 1803411456 da4a09165bd52ca6d7f21eb2b2ed6bb2248b270a921c7ae197e688454157123b
image_digest product "$m/product" 2120019968 ab7c4028917506574ddf4fdb0830583fc0dd475e429e2853761cd04a9f7ae654
image_digest vendor "$m/vendor" 1032085504 4d5b63c20a1b5a5f2aff62fb6975276d84775456ed5fc1d32d52f3a4e7d71e34
image_digest system_ext "$m/system_ext" 989319168 173059a959e0cd6c7bd973c5c1120418695860479e38c8c07aa60c4f5a6b7f77
image_digest dtbo "$b/dtbo" 8388608 reference
image_digest socko "$b/socko" 78643200 reference
image_digest optics "$b/optics" 33554432 reference
image_digest prism "$b/prism" 293601280 reference
echo "BL $(getprop ro.bootloader), recovery $(uname -r)"
echo "Recovery info: $(getprop ro.boot.verifiedbootstate) / $(getprop ro.boot.veritymode) / $(getprop ro.boot.vbmeta.device_state)"
echo "Recovery boot reason: $(getprop ro.boot.bootreason | cut -c 1-48)"
if grep -q ' /sys/fs/pstore ' /proc/mounts; then echo "pstore mounted"; else echo "pstore not confirmed"; fi
for old in /sys/fs/pstore/console-ramoops-0 /sys/fs/pstore/console-ramoops /proc/last_kmsg /sys/fs/pstore/dmesg-ramoops-0; do
    if head -c 1 "$old" >/dev/null 2>&1; then
        echo "Readable $old"
        strings "$old" | grep -iE 'kernel panic|init:.*(fatal|reboot|aborting)|dm-verity.*(fail|corrupt)|failed to mount|avb_slot_verify failed' |
          grep -ivE 'serial|imei|cmdline|command line|androidboot\.|key=|/data/|token|password' |
          sed -E 's/[0-9A-Fa-f]{12,}/[id]/g' | cut -c 1-120 | tail -n 4
        break
    fi
done
dmesg 2>/dev/null | grep -iE 'ramoops|pstore|last_kmsg' |
    grep -ivE 'serial|imei|cmdline|command line|androidboot\.|key=|/data/|token|password' |
    sed -nE 's/.*denied *\{ ([a-z_ ]+) \}.*tcontext=u:object_r:([a-z0-9_]+):s0.*tclass=([a-z_]+).*/denied \1 \2 \3/p; s/.*(Registered ramoops as persistent store backend).*/\1/p' | sort -u | head -n 3
exit 0
