#!/usr/bin/env bash
set -euo pipefail
umask 077
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."
mode=${1:?Expected graph, minidebug, or stage}
[[ $mode == graph || $mode == minidebug || $mode == stage ]]
root=$PWD
abi=${AVD_ABI:-arm64-v8a}
if [[ $(uname -m) != x86_64 ]]; then
    printf 'Both AVD guest ABIs build on a Linux x86_64 host.\n' >&2
    exit 1
fi
out=${AVD_BUILD_OUTPUT:-$root/out}
work=${AVD_WORK_DIR:-$out/work/$abi}
inputs=$root/out/inputs/$abi/x86_64
source=$(realpath -e -- "${AVD_SOURCE:?Set AVD_SOURCE to the audited, prepared LineageOS tree}")
runtime=$(realpath -e -- "${AVD_BUILDER_ROOT:?Set AVD_BUILDER_ROOT to the prepared Linux builder root}")
host_tools=$(realpath -e -- "${AVD_HOST_TOOLS:?Set AVD_HOST_TOOLS to the supplemental AOSP host tools}")
host_path=$(realpath -e -- "${AVD_HOST_PATH:?Set AVD_HOST_PATH to the AOSP host PATH directory}")
go=$(realpath -e -- "${AVD_GO:?Set AVD_GO to the Go toolchain directory}")
history=$(realpath -e -- "${AVD_SDK_HISTORY:?Set AVD_SDK_HISTORY to the source-built framework API history}")
lock=$root/locks/inputs.json
lineage_version=$(jq -er .lineage.version "$lock")
manifest=$root/locks/lineage-24.0.xml
build=/mnt/work/soong-avd-probe
read -r lunch device kernel_path android_arch webview_sha < <(jq -er --arg abi "$abi" '
    .targets[$abi] | [.lunch,.device,.kernel,.android_arch,.webview.apk_sha256] | @tsv
' "$lock")
IFS=- read -r product target_release variant <<< "$lunch"
ninja=/mnt/source/prebuilts/build-tools/linux-x86/bin/ninja
jdk=/mnt/source/prebuilts/jdk/jdk21/linux-x86
artifact=$build/target/product/$device/lineage_gta8-ota.zip
kernel=$source/$kernel_path
[[ "$lunch" == lineage_gta8-cp2a-user && "$device" == gta8 && "$abi" == arm64-v8a ]]
test -s "$kernel"
test -s "$source/vendor/samsung/gta8/gta8-vendor.mk"
test -s "$source/device/samsung/gta8/prebuilts/dtb.img"

mkdir -p "$work"/{tmp,home,go-cache,tools,soong-avd-probe} "$out/local"
for path in "$work" "$source"; do
    case $(findmnt -n -o FSTYPE -T "$path") in
        tmpfs|ramfs) printf 'Use disk-backed storage for %s.\n' "$path" >&2; exit 1 ;;
    esac
done
printf '%s  %s\n' "$(jq -er .lineage.manifest_sha256 "$lock")" "$manifest" | sha256sum --check --status
printf '%s  %s\n' "$webview_sha" "$inputs/webview/SystemWebView64.apk" | sha256sum --check --status
test -f "$source/Android.bp"
cp -a -- "$host_tools"/. "$work/tools/"
test -x "$work/tools/ziptime"
test -x "$host_path/zip"
for tool in ckati ninja toybox; do
    cp -p -- "$inputs/aosp-host-tools/bin/$tool" "$work/tools/$tool"
done
cutoff=$(jq -er .lineage.source_date "$lock")
epoch=$(date -u -d "$cutoff 23:59:59 UTC" +%s)
commit=$(jq -er .lineage.commit "$lock")
cp -- "$manifest" "$work/avd-public-baseline-manifest.xml.new"
if ! cmp -s -- "$work/avd-public-baseline-manifest.xml.new" "$work/avd-public-baseline-manifest.xml"; then
    mv -- "$work/avd-public-baseline-manifest.xml.new" "$work/avd-public-baseline-manifest.xml"
else
    rm -- "$work/avd-public-baseline-manifest.xml.new"
fi
"${PYTHON:-python3}" - "$inputs/webview/NOTICE" "$work/webview-notice.html" <<'PY'
import html
from pathlib import Path
import sys

notice, output = map(Path, sys.argv[1:])
document = f'<!doctype html>\n<meta charset="utf-8"><pre>{html.escape(notice.read_text(encoding="utf-8"))}</pre>\n'
if not output.exists() or output.read_text(encoding="utf-8") != document:
    output.write_text(document, encoding="utf-8")
PY

history_files=$(PYTHONPATH="$root/build-common/python:$root/scripts" "${PYTHON:-python3}" - "$history" "$work" <<'PY'
from pathlib import Path
import sys
from source_inputs import sdk_history_mounts, sdk_resource_jars

history, work = map(Path, sys.argv[1:])
resource_jars = sdk_resource_jars(history, work / "sdk-resource-jars")
for destination, source in sdk_history_mounts().items():
    print(resource_jars.get(source, history / source), destination, sep="\t")
PY
)
history_mounts=()
while IFS=$'\t' read -r input destination; do
    history_mounts+=(--ro-bind "$input" "/mnt/source/$destination")
done <<< "$history_files"

sandbox=(bwrap --unshare-all --die-with-parent --new-session --clearenv
    --ro-bind "$runtime" / --proc /proc --dev /dev --tmpfs /mnt
    --ro-bind "$source" /mnt/source --bind "$work" /mnt/work
    --bind "$out/local" /mnt/artifacts --bind "$work/tmp" /tmp
    --ro-bind "$work/tools" /mnt/source/prebuilts/build-tools/linux-x86/bin
    --ro-bind "$host_path" /mnt/source/prebuilts/build-tools/path/linux-x86
    --ro-bind "$go" /mnt/source/prebuilts/go/linux-x86
    --ro-bind "$inputs/jdk" "$jdk"
    --ro-bind "$history" /mnt/source/build/source-avd-sdk-history
    "${history_mounts[@]}"
    --ro-bind "$inputs/aosp-host-tools-java/framework/metalava.jar" /mnt/source/tools/metalava/metalava/aosstudio-metalava.jar
    --ro-bind "$inputs/webview/SystemWebView64.apk" "/mnt/source/external/chromium-webview/prebuilt/$android_arch/webview.apk"
    --ro-bind "$work/webview-notice.html" /mnt/source/external/chromium-webview/NOTICE.html
    --setenv HOME /mnt/work/home --setenv TMPDIR /tmp --setenv OUT_DIR "$build" --setenv GOCACHE /mnt/work/go-cache
    --setenv SOURCE_DATE_EPOCH "$epoch" --setenv BUILD_DATETIME "$epoch" --setenv BUILD_NUMBER "gta8.${commit:0:12}"
    --setenv BUILD_USERNAME gta8 --setenv BUILD_HOSTNAME actions --setenv LINEAGE_BUILD_DATE "${cutoff//-/}"
    --setenv LINEAGE_BUILD_MANIFEST_XML_INPUT /mnt/work/avd-public-baseline-manifest.xml
    --setenv ALLOW_MISSING_DEPENDENCIES true --setenv FORCE_BUILD_LLVM_COMPONENTS true
    --setenv SOONG_NINJA ninja --setenv SOONG_PARTIAL_COMPILE false --setenv NINJA_STATUS '[%f/%t] '
    --setenv USE_DEX2OAT_DEBUG false --setenv USE_FIXED_TIMESTAMP_IMG_FILES true
    --setenv PATH "$jdk/bin:/usr/bin:/bin" --setenv LC_ALL C.UTF-8 --setenv TZ UTC
    --setenv JAVA_HOME "$jdk" --setenv OVERRIDE_ANDROID_JAVA_HOME prebuilts/jdk/jdk21/linux-x86
    --setenv GOPROXY off --setenv GOSUMDB off --setenv GOTOOLCHAIN local
    --setenv TARGET_PRODUCT "$product" --setenv TARGET_RELEASE "$target_release" --setenv TARGET_BUILD_VARIANT "$variant"
    --setenv LINEAGE_BUILD "${product#lineage_}"
    --chdir /mnt/source)

ninja_command=("${sandbox[@]}"
    --setenv PATH "$jdk/bin:/mnt/source/prebuilts/build-tools/path/linux-x86:/usr/bin:/bin"
    "$ninja")
if [[ $mode == stage ]]; then
    [[ $# == 2 && -f $work/stage.ninja ]]
    stage_run=("${ninja_command[@]}" -f /mnt/work/stage.ninja -d nothreads -d keepdepfile -j"${BUILD_JOBS:-8}")
    exec "${stage_run[@]}" aosstudio_stage
fi
run=("${ninja_command[@]}" -f "$build/combined-$product.ninja" -d nothreads -d keepdepfile)
if [[ $mode == graph && $# == 2 && $2 == --check-inputs ]]; then
    # Same cwd, environment and mounts as Ninja. Never execute an input.
    missing=0
    "${sandbox[@]}" /usr/bin/python3 -I -B -S "$root/scripts/graph_inputs.py" || missing=$?
    goals=("$artifact")
    if [[ -s $work/gta8-validators.ninja ]]; then
        run=("${ninja_command[@]}" -f /mnt/work/gta8-validators.ninja -d nothreads -d keepdepfile)
        goals+=(gta8_validations_all)
    fi
    # Preserve Ninja's own diagnostic and error code even if the inventory failed.
    "${run[@]}" -n "${goals[@]}" >/dev/null
    exit "$missing"
fi
if [[ $mode == graph && $# -gt 1 ]]; then
    [[ $# == 2 && $2 == --validators && -s $work/gta8-validators.ninja ]]
    run=("${ninja_command[@]}" -f /mnt/work/gta8-validators.ninja -d nothreads -d keepdepfile)
    "${run[@]}" -t commands gta8_validations_all | awk '/&& false[[:space:]]*$/ { print substr($0, 1, 350) > "/dev/stderr"; blocked = 1 }
        END { exit blocked }'
    exec "${run[@]}" -t graph "$artifact" gta8_validations_all
fi
if [[ -n ${AVD_HOST_FRAMEWORK:-} ]]; then
    mkdir -p "$work/soong-avd-probe/host/linux-x86/framework"
    cp -p -- "$AVD_HOST_FRAMEWORK"/{jarjar,turbine}.jar "$work/soong-avd-probe/host/linux-x86/framework/"
fi
if [[ $mode != minidebug ]]; then
    "${sandbox[@]}" /bin/bash build/soong/soong_ui.bash --make-mode --skip-soong-tests --skip-ninja -j"${BUILD_JOBS:-4}" otapackage >&2
fi
if [[ $mode != minidebug ]]; then
    "${run[@]}" -t commands "$artifact" | awk '
      /&& false[[:space:]]*$/ { if (blocked++ < 50) print substr($0, 1, 900) }
      /device\/samsung\/gta8\/prebuilts\/Image/ { hardware++ }
      /ota_from_target_files/ { ota++ }
      END { printf "gta8 graph: %d commands, %d blocked, %d kernel references, %d OTA references\n", NR,blocked,hardware,ota
            exit !NR || blocked || !hardware || !ota }' | tee "$out/graph.log" >&2
fi
intermediate="$build/soong/.intermediates"
minidebug="$intermediate/art/tools/create_minidebuginfo/create_minidebuginfo/linux_glibc_x86_64/create_minidebuginfo"
libcxx="$intermediate/prebuilts/clang/host/linux-x86/libc++/linux_glibc_x86_64_shared/libc++.so"
if [[ $mode == graph ]]; then
    # A dry run needs to resolve the tool path. The support step builds it.
    [[ -e $work/tools/create_minidebuginfo ]] || touch -- "$work/tools/create_minidebuginfo"
    "${run[@]}" -t graph "$minidebug" "$libcxx" > "$work/minidebug.dot"
    exec "${run[@]}" -t graph "$artifact"
fi
if [[ ! -x $work/tools/create_minidebuginfo ]]; then
    # Ninja lists the MiniDebugInfo tool even for strip rules that never invoke it.
    # The empty dependency can be read, but cannot serve as an executable.
    touch -- "$work/tools/create_minidebuginfo"
    "${run[@]}" -j"${BUILD_JOBS:-8}" "$minidebug" "$libcxx" >&2
    mkdir -p "$work/tools/art-host"
    "${sandbox[@]}" /bin/cp -- "$minidebug" "$libcxx" /mnt/work/tools/art-host/
    cat > "$work/tools/create_minidebuginfo" <<'MINIDEBUG'
#!/bin/sh
set -eu
tool_dir=${0%/*}/art-host
export LD_LIBRARY_PATH="$tool_dir${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
exec "$tool_dir/create_minidebuginfo" "$@"
MINIDEBUG
    chmod 0755 -- "$work/tools/create_minidebuginfo"
fi
