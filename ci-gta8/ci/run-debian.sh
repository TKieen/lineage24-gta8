#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."
mode=${1:?expected start, stop, or a stage operation}
[[ "$RUNNER_OS" == Linux && "$GITHUB_ACTIONS" == true && $(uname -m) == x86_64 ]]
name=gta8-distro-${GITHUB_RUN_ID}-${GITHUB_RUN_ATTEMPT}
image=docker.io/library/debian:trixie-slim@sha256:ab3b3c8c5159eebfca4376430132d53c4d425f869c765ecbe47177a030da575d
# A single pinned container per runner. Only the source workspace is bound.
# Nested build commands are further isolated by bubblewrap.
case "$mode" in
 start)
   docker run -d --init --rm --name "$name" --workdir /workspace \
     --mount "type=bind,src=$PWD,dst=/workspace" \
     --security-opt seccomp=unconfined --security-opt apparmor=unconfined --security-opt systempaths=unconfined \
     --env AVD_ABI --env BUILD_JOBS --env PYTHONDONTWRITEBYTECODE=1 --env LC_ALL=C.UTF-8 \
     --env TZ=UTC --env PYTHONPATH=/workspace/build-common/python \
     "$image" sleep infinity
   docker exec "$name" bash ci/setup-debian.sh build
   docker exec "$name" install -d -o "$(id -u)" -g "$(id -g)" /home/avd
   docker exec --user "$(id -u):$(id -g)" "$name" bwrap --unshare-all --ro-bind / / --dev /dev --proc /proc /bin/true
   exit 0 ;;
 stop)
   if docker container inspect "$name" >/dev/null 2>&1; then docker stop -t 8 "$name" >/dev/null; fi
   exit 0 ;;
 source|tools|graph|build) ;;
 *) echo "Unknown operation"; exit 1 ;;
esac
[[ "$STAGE" =~ ^[a-z0-9][a-z0-9_-]{0,95}$ ]]
echo "$(date -u +%FT%TZ) $STAGE / $mode"
df -h "$SPLIT_DIR"
docker exec --user "$(id -u):$(id -g)" --env HOME=/home/avd "$name" \
    python3 scripts/measure.py --stage "$mode" --disk "$SPLIT_DIR" --min-free-gib 8 \
       --report "$SPLIT_DIR/$mode-disk.jsonl" -- python3 scripts/stage.py "$mode" "$STAGE"
jq -r 'select(.event=="finish") | "Finished " + .stage + " in " + ((.elapsed_seconds | round) | tostring) + " seconds, lowest free space " + ((.min_available_bytes / 1073741824 | floor) | tostring) + " GiB."' "$SPLIT_DIR/$mode-disk.jsonl" >> "$GITHUB_STEP_SUMMARY"
