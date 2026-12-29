#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."
mode=${1:?expected start, stop or a stage operation}
[[ "$RUNNER_OS" == Linux && "$GITHUB_ACTIONS" == true && $(uname -m) == x86_64 ]]
name=gta8-distro-${GITHUB_RUN_ID}-${GITHUB_RUN_ATTEMPT}
options=(--rm --init --workdir /workspace
  --mount "type=bind,src=$PWD,dst=/workspace"
  --security-opt seccomp=unconfined --security-opt apparmor=unconfined --security-opt systempaths=unconfined
  --env "AVD_RUN_UID=$(id -u)" --env "AVD_RUN_GID=$(id -g)"
  --env AVD_ABI --env BUILD_JOBS)
# Use the original bwrap launcher with the same non-root UID and cleared groups
# for every step. The only host bind is the private workspace of this CI job.
case "$mode" in
 start)
   context=$(mktemp -d "$RUNNER_TEMP/debian.XXXXXXXX")
   cp ci/setup-debian.sh "$context/setup-debian.sh"
   docker build -t "$name" -f - "$context" <<'EOF'
FROM docker.io/library/debian:trixie-slim@sha256:ab3b3c8c5159eebfca4376430132d53c4d425f869c765ecbe47177a030da575d
COPY setup-debian.sh /tmp/setup-debian.sh
RUN bash /tmp/setup-debian.sh build
EOF
   set -- bwrap --unshare-all --ro-bind / / --dev /dev --proc /proc /bin/true ;;
 stop)
   # Every container is removed at exit. The image exists only on this ephemeral runner.
   exit 0 ;;
 source|tools|graph|build)
   [[ "$STAGE" =~ ^[a-z0-9][a-z0-9_-]{0,95}$ ]]
   echo "$(date -u +%FT%TZ) $STAGE / $mode"
   df -h "$SPLIT_DIR"
   set -- python3 scripts/measure.py --stage "$mode" --disk "$SPLIT_DIR" --min-free-gib 8 \
       --report "$SPLIT_DIR/$mode-disk.jsonl" -- python3 scripts/stage.py "$mode" "$STAGE" ;;
 *) echo "Unknown operation"; exit 1 ;;
esac
docker run "${options[@]}" "$name" bash -ec '
    export HOME=/home/avd PYTHONPATH=/workspace/build-common/python PYTHONDONTWRITEBYTECODE=1
    export LC_ALL=C.UTF-8 TZ=UTC
    install -d -o "$AVD_RUN_UID" -g "$AVD_RUN_GID" "$HOME"
    exec setpriv --reuid "$AVD_RUN_UID" --regid "$AVD_RUN_GID" --clear-groups -- "$@"
' bash "$@"
if [[ "$mode" != start ]]; then
    jq -r 'select(.event=="finish") | "Finished " + .stage + " in " + ((.elapsed_seconds | round) | tostring) + " seconds, lowest free space " + ((.min_available_bytes / 1073741824 | floor) | tostring) + " GiB."' "$SPLIT_DIR/$mode-disk.jsonl" >> "$GITHUB_STEP_SUMMARY"
fi
