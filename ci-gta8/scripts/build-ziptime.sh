#!/usr/bin/env bash
# Build the on-host timestamp normalizer used by recovery-resource.dat.
set -euo pipefail
ziptime_root=$(realpath -e -- "$1/build/make/tools/ziptime")
dest=$(realpath -e -- "$2")
c++ -O2 -std=c++17 -D_FILE_OFFSET_BITS=64 \
    "$ziptime_root"/{ZipTime,ZipEntry,ZipFile}.cpp -o "$dest/ziptime"
test -x "$dest/ziptime"
