#!/usr/bin/env bash
set -euo pipefail
here=$(cd "$(dirname "$0")/.." && pwd)
base=$1
cd "$base/android"
cfg() { jq -er ".$1" "$here/config/source.json"; }
export PATH="$base/bin:$PATH" GIT_TERMINAL_PROMPT=0 REPO_NO_INTERACTIVE=1
export GIT_CONFIG_GLOBAL="$base/gitconfig"
git config --global user.name 'GTA8 Builder'
git config --global user.email 'gta8-builder@users.noreply.github.com'
git config --global color.ui false
mkdir -p "$base/bin"
curl -fsSL --retry 3 https://storage.googleapis.com/git-repo-downloads/repo -o "$base/bin/repo"
echo "d5a78beb87231cadcab6cf40a4db7ea563db70e67a21c249c99090fed6b448a7  $base/bin/repo" | sha256sum -c -
chmod +x "$base/bin/repo"
repo init -u https://github.com/LineageOS/android.git -b "$(cfg manifest_commit)" \
  --manifest-upstream-branch refs/heads/lineage-24.0 --depth=1 --no-clone-bundle --git-lfs
test "$(git -C .repo/manifests rev-parse HEAD)" = "$(cfg manifest_commit)"
mkdir -p .repo/local_manifests
cat > .repo/local_manifests/gta8-build.xml <<EOF
<manifest>
  <extend-project name="LineageOS/android_tools_extract-utils" path="tools/extract-utils" revision="$(cfg extract_utils_commit)" upstream="refs/heads/lineage-24.0" />
  <extend-project name="LineageOS/android_prebuilts_extract-tools" path="prebuilts/extract-tools" revision="$(cfg extract_tools_commit)" upstream="refs/heads/lineage-24.0" />
  <extend-project name="LineageOS/android_vendor_lineage" path="vendor/lineage" revision="$(cfg lineage_config_commit)" upstream="refs/heads/lineage-24.0" />
</manifest>
EOF
# Before sync, a plain "repo list" includes only checked-out projects.
repo manifest -o "$base/planned.xml"
python3 - "$base/planned.xml" > "$base/projects.txt" <<'PY'
import sys
from xml.etree import ElementTree as ET
tree = ET.parse(sys.argv[1])
paths = {p.get("path", p.get("name")) for p in tree.iter("project")}
required = {"build/make", "build/soong", "vendor/lineage", "tools/extract-utils", "prebuilts/extract-tools"}
if not required.issubset(paths):
    raise SystemExit(f"Unresolved manifest: {sorted(required-paths)}")
print("\n".join(sorted(paths)))
PY
echo "Planned source projects: $(wc -l < "$base/projects.txt")"
repo sync -c -j3 --fail-fast --no-clone-bundle --no-tags tools/extract-utils prebuilts/extract-tools vendor/lineage
test "$(git -C tools/extract-utils rev-parse HEAD)" = "$(cfg extract_utils_commit)"
test "$(git -C prebuilts/extract-tools rev-parse HEAD)" = "$(cfg extract_tools_commit)"
test "$(git -C vendor/lineage rev-parse HEAD)" = "$(cfg lineage_config_commit)"
grep -Fx "aosp_target_release=$(cfg release)" vendor/lineage/vars/aosp_target_release
(
    cd device/samsung/gta8
    PYTHONPATH=../../../tools/extract-utils python3 -B extract-files.py "$base/dump"
)
test -s vendor/samsung/gta8/Android.bp
test -s vendor/samsung/gta8/gta8-vendor.mk
echo 'Verified source manifest, device tree, kernel and generated vendor configuration.'
