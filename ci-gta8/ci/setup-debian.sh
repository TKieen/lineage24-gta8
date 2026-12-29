#!/usr/bin/env bash
set -euo pipefail

export DEBIAN_FRONTEND=noninteractive
packages=(ca-certificates curl git jq make python3 rsync unzip util-linux xz-utils zip zstd)
case "$1" in
    base) ;;
    build)
        packages+=(
            bc bison bubblewrap build-essential bzip2 file flex gperf imagemagick
            libncurses-dev libssl-dev libxml2-utils lz4 m4 patch perl procps xxd zlib1g-dev
        )
        ;;
    verify)
        packages+=(
            bubblewrap iproute2 libasound2t64 libegl1 libgl1 libnss3 libpulse0
            libx11-xcb1 libxcb-cursor0 libxkbcommon-x11-0 shared-mime-info x11-utils xauth xdotool xvfb
        )
        ;;
    *) printf 'Unknown Debian dependency group %s\n' "$1" >&2; exit 2 ;;
esac

apt-get update
apt-get install --yes --no-install-recommends "${packages[@]}"
rm -rf -- /var/lib/apt/lists/*
