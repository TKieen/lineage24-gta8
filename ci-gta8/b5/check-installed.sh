#!/system/bin/sh
# SPDX-License-Identifier: Apache-2.0
# Validate exactly the public DXJ5 image set, including padding and AVB footers.
PATH=/system/bin
export PATH
exec > /tmp/gta8-install-check
r3b_match() {
    node=$1
    length=$2
    expected=$3
    actual=$(head -c "$length" "$node" 2>/dev/null | sha256sum | cut -c 1-64)
    if [ "$actual" != "$expected" ]; then
        echo "STOP: $node SHA-256 mismatch"
        exit 1
    fi
    echo "$node verified"
}
case "$1" in
    logical)
        r3b_match "$2" 1803411456 da4a09165bd52ca6d7f21eb2b2ed6bb2248b270a921c7ae197e688454157123b
        r3b_match "$3" 2120019968 ab7c4028917506574ddf4fdb0830583fc0dd475e429e2853761cd04a9f7ae654
        r3b_match "$4" 1032085504 4d5b63c20a1b5a5f2aff62fb6975276d84775456ed5fc1d32d52f3a4e7d71e34
        r3b_match "$5" 989319168 173059a959e0cd6c7bd973c5c1120418695860479e38c8c07aa60c4f5a6b7f77
        ;;
    physical)
        r3b_match /dev/block/by-name/boot 67108864 b46d8847275aaa3ec2afd4c8a8f72e04cb265fa4f013fbd364862adf04bf53e5
        r3b_match /dev/block/by-name/vbmeta 12288 390ba96a5c38bdec54dea43ed3ddb927b32ef6ba40172745e54654a6ba75b378
        ;;
    *) exit 1 ;;
esac
exit 0
