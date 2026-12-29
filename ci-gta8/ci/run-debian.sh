#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."
group=${1:?Expected a Debian dependency group}
shift
test "$#" -gt 0

image=docker.io/library/debian:trixie-slim@sha256:ab3b3c8c5159eebfca4376430132d53c4d425f869c765ecbe47177a030da575d
host=$(uname -m)
[[ "$host" == x86_64 ]] || exit 2
[[ "$group" == build || "$group" == base ]] || exit 2
options=(--rm --init --workdir /workspace --mount "type=bind,src=$PWD,dst=/workspace"
    --security-opt seccomp=unconfined --security-opt apparmor=unconfined --security-opt systempaths=unconfined
    --env "AVD_RUN_UID=$(id -u)" --env "AVD_RUN_GID=$(id -g)"
    --env AVD_ABI --env BUILD_JOBS)
# No Docker socket, credential store, GitHub environment or token within this container.
exec docker run "${options[@]}" "$image" bash -ec '
    group=$1
    shift
    bash ci/setup-debian.sh "$group"
    export HOME=/home/avd PYTHONPATH=/workspace/build-common/python PYTHONDONTWRITEBYTECODE=1
    export LC_ALL=C.UTF-8 TZ=UTC
    install -d -o "$AVD_RUN_UID" -g "$AVD_RUN_GID" "$HOME"
    groups=(--clear-groups)
    runner=(setpriv --reuid "$AVD_RUN_UID" --regid "$AVD_RUN_GID" "${groups[@]}" --)
    if [[ "$group" != base ]]; then
        "${runner[@]}" bwrap --unshare-all --ro-bind / / --dev /dev --proc /proc /bin/true
    fi
    exec "${runner[@]}" "$@"
' bash "$group" "$@"
