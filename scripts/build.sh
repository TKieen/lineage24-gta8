#!/usr/bin/env bash
set -euo pipefail
here=$(cd "$(dirname "$0")/.." && pwd)
base=$1
cfg() { jq -er ".$1" "$here/config/source.json"; }
cd "$base/android"
available=$(df -B1 --output=avail . | tail -1)
(( available >= $(cfg storage_budget_bytes) )) || { echo "Insufficient space for the selected build budget."; exit 78; }
export PATH="$base/bin:$PATH" GIT_TERMINAL_PROMPT=0 REPO_NO_INTERACTIVE=1
export GIT_CONFIG_GLOBAL="$base/gitconfig"
repo sync -c --no-tags --no-clone-bundle --fail-fast -j6
repo manifest -r -o "$base/resolved.xml"
test "$(git -C device/samsung/gta8 rev-parse HEAD)" = "$(cfg device_commit)"
test "$(git -C vendor/lineage rev-parse HEAD)" = "$(cfg lineage_config_commit)"
test -s vendor/samsung/gta8/gta8-vendor.mk
export BUILD_USERNAME=gta8 BUILD_HOSTNAME=actions
combo="$(cfg product)-$(cfg release)-$(cfg variant)"
set +u
source build/envsetup.sh
lunch "$combo"
test "$TARGET_DEVICE" = gta8 || test "$(get_build_var TARGET_DEVICE)" = gta8
test "$TARGET_BUILD_VARIANT" = user
m -j"$(nproc)" bacon
set -u
out="$base/android/out/target/product/gta8"
shopt -s nullglob
files=("$out"/lineage-24.0-*-gta8.zip)
(( ${#files[@]} == 1 )) || { echo 'Expected a single built package'; exit 1; }
rom=${files[0]}
test -s "$rom.sha256sum"
(cd "$out" && sha256sum -c "$(basename "$rom").sha256sum")
python3 -B "$here/scripts/verify_ota.py" "$rom" > "$base/built.json"
cat "$base/built.json"
echo "rom=$rom" >> "$GITHUB_OUTPUT"
printf '### Source build\n\n`%s`\n\nSHA-256 `%s`\n\nHardware testing is still required.\n' \
   "$(basename "$rom")" "$(sha256sum "$rom" | cut -d' ' -f1)" >> "$GITHUB_STEP_SUMMARY"
