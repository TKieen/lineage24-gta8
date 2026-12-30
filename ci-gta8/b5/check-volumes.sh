#!/system/bin/sh
# SPDX-License-Identifier: Apache-2.0
# This runs in Lineage Recovery. Print only public partition geometry and status.
PATH=/system/bin
export PATH
exec > /tmp/gta8-volume-report
echo "DXJ5 B5 / RC1 - volume check only"
echo "name: path / bytes / SELinux type"
for name in cache userdata metadata super boot recovery vbmeta vendor system product system_ext; do
    case "$name" in
        vendor|system|product|system_ext) node=/dev/block/mapper/$name ;;
        *) node=/dev/block/by-name/$name ;;
    esac
    status=unresolved
    if readlink -f "$node" >/dev/null 2>&1; then status=ok; fi
    bytes=$(blockdev --getsize64 "$node" 2>/dev/null) || bytes=unavailable
    label=$(ls -ZdL "$node" 2>/dev/null | sed -n 's/.*u:object_r:\([a-zA-Z0-9_]*\):s0.*/\1/p')
    printf '%s: %s / %s / %s\n' "$name" "$status" "$bytes" "$label"
done
echo "Expected metadata 16777216, super 6840909824"
echo "Relevant access errors (if logged)"
dmesg 2>/dev/null | grep -E 'avc: *denied.*(metadata_block_device|super_block_device|mmcblk0p45|mmcblk0p49|name="metadata"|name="super")' |
    sed -n 's/.*denied *{ \([a-z_ ]*\) }.*scontext=u:r:\([a-z0-9_]*\):s0.*tcontext=u:object_r:\([a-z0-9_]*\):s0.*tclass=\([a-z_]*\).*/\2 \1 \3 \4/p' | tail -n 3
echo "Check ended. No ROM install or format requested."
exit 0
