# SPDX-License-Identifier: Apache-2.0
# Adapted for the physical SM-X205 from aosstudio/avd scripts/target.py,
# revision ed845b74304e8b01f7cf38704cd9f2ed25305cd3.
"""Select the physical GTA8 LTE target independently of the Linux host."""

import json
import os
from pathlib import Path
from platform import machine
from typing import TypedDict


class Target(TypedDict):
    lunch: str
    device: str
    kernel: str
    android_arch: str
    webview: dict[str, str]


ROOT = Path(__file__).resolve().parents[1]
LOCK = json.loads((ROOT / "locks/inputs.json").read_text(encoding="utf-8"))
ABI = os.environ.get("AVD_ABI", "arm64-v8a")
HOST_ARCH = machine()
if ABI != "arm64-v8a" or ABI not in LOCK["targets"]:
    raise ValueError(f"Expected the arm64-v8a target lock for SM-X205, got {ABI}")

# Keep the pinned tool inputs. Never use the emulator product name or kernel.
TARGET: Target = {
    "lunch": "lineage_gta8-cp2a-user",
    "device": "gta8",
    "kernel": "device/samsung/gta8/prebuilts/Image",
    "android_arch": "arm64",
    "webview": LOCK["targets"][ABI]["webview"],
}
INPUTS = ROOT / "out" / "inputs" / ABI / HOST_ARCH
IMAGE = "lineage_gta8-ota.zip"
PLAN_ARCHIVE = f"plan-{ABI}.tar.zst"
