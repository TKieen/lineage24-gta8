#!/system/bin/sh
# SPDX-License-Identifier: Apache-2.0
# Read only. Compare an in-memory first block plus all remaining on-device bytes
# against the corresponding complete image from the signed DXJ5 r3 build.
PATH=/system/bin
export PATH
exec > /tmp/gta8-body-report
fail() {
    echo "STOP $1"
    exit 1
}
r3_sha256() {
    sha256sum | cut -c 1-64
}
r3_prefix_sha256() {
    head -c "$2" "$1" 2>/dev/null | r3_sha256
}
partition() {
    case "$1" in
        system) size=1803411456
            first=61d459ed780278d18a6465d8f9afcf984a4032a17ae90080945983467aacaa2b
            image=da4a09165bd52ca6d7f21eb2b2ed6bb2248b270a921c7ae197e688454157123b ;;
        product) size=2120019968
            first=75ee87c43920ae830cb7b817e0e80b6e2d468dc1a3f3a70b37c7e0ea5fb2b240
            image=ab7c4028917506574ddf4fdb0830583fc0dd475e429e2853761cd04a9f7ae654 ;;
        *) fail "Bad target" ;;
    esac
    name=$1
    node=$2
    block="/tmp/gta8-$name.block"
    case "$node" in /dev/block/dm-[0-9]*) ;; *) fail "$name mapper path" ;; esac
    [ -b "$node" ] && [ "$(blockdev --getsize64 "$node")" = "$size" ] || fail "$name size"
    [ "$(readlink -f "/dev/block/mapper/$name")" = "$node" ] || fail "$name mapping"
    [ -r /proc/mounts ] || fail "Mount list unavailable"
    if grep -qE "^($node|/dev/block/mapper/$name) | /(mnt/)?$name " /proc/mounts; then
        fail "$name mounted"
    fi
    [ "$(r3_sha256 < "$block")" = "$first" ] || fail "$name package"
    case "$mode" in
        check|prepare-product)
            if [ "$mode" = prepare-product ] && [ "$name" = product ]; then
                echo "product size and mapping verified for full restore"
                return 0
            fi
            calculated=$({ cat "$block"; dd if="$node" bs=4096 skip=1 2>/dev/null; } | r3_sha256)
            if [ "$calculated" != "$image" ]; then
                echo "$name candidate SHA-256 $calculated"
                return 1
            fi
            echo "$name full image with original first block: match"
            ;;
        ready)
            [ "$(blockdev --getro "$node")" = 0 ] || fail "$name read-only"
            ;;
        verify-system|verify-product)
            if [ "$mode" = "verify-$name" ]; then
                calculated=$(r3_sha256 < "$node")
                [ "$calculated" = "$image" ] || fail "$name readback $calculated"
                echo "$name SHA-256 verified $calculated"
            fi
            ;;
        after)
            [ "$(r3_prefix_sha256 "$node" 4096)" = "$first" ] || fail "$name readback"
            echo "$name original first block verified"
            ;;
        *) fail "Invalid operation" ;;
    esac
}
mode=$1
[ "$2" != "$3" ] || fail "Same device"
if [ "$mode" = ready ]; then
    # Allow ueventd to publish both names after remapping the logical devices.
    sleep 1
fi
if [ "$mode" = check ] || [ "$mode" = prepare-product ]; then
    b=/dev/block/by-name
    [ "$(r3_prefix_sha256 "$b/boot" 67108864)" = 63ccdbb5e255d29e866c8c02164108212cb1e3b3f53e94a780c806e7622d26bd ] || fail "boot"
    [ "$(r3_prefix_sha256 "$b/vbmeta" 12288)" = 390ba96a5c38bdec54dea43ed3ddb927b32ef6ba40172745e54654a6ba75b378 ] || fail "vbmeta"
    [ "$(r3_prefix_sha256 "$b/recovery" 67108864)" = cf04f023add70546e373e1f82c6843310101fc67f447dd088fdf391a0a01e407 ] || fail "recovery"
    echo "Verified r3 boot, vbmeta and RC2."
fi
errors=0
partition system "$2" || errors=1
partition product "$3" || errors=1
exit "$errors"
