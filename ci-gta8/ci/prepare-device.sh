#!/usr/bin/env bash
# Stage public hardware inputs on a fresh Linux host. No ROM from the PC.
set -euo pipefail
cd "$(dirname "$0")/.."
[[ $PWD == */ci-gta8 && "$RUNNER_OS" == Linux && "$GITHUB_ACTIONS" == true ]]
unset GH_TOKEN GITHUB_TOKEN GITHUB_OUTPUT
export PYTHONDONTWRITEBYTECODE=1
mkdir -p out
tmp=$(mktemp -d "$RUNNER_TEMP/gta8-source.XXXXXXXX")
trap 'rm -rf -- "$tmp"' EXIT
base=$tmp/hardware
/usr/bin/python3 -m venv "$tmp/readers"
"$tmp/readers/bin/pip" install -q --disable-pip-version-check --only-binary=:all: \
  brotli==1.2.1 dissect.extfs==3.15 dissect.cstruct==4.7 dissect.util==3.24
args=()
if [[ -n ${STAGE:-} && $STAGE != plan ]]; then
    [[ ${GTA8_PLAN_SHA256:-} =~ ^[a-f0-9]{64}$ ]]
    args+=(--pinned-only)
fi
"$tmp/readers/bin/python" ../scripts/prepare.py "$base" "${args[@]}"
bash ../scripts/prepare-source.sh "$base"
python3 -B ci/device.py "$base" "$PWD/out/hardware"
cat out/hardware/receipt.json
