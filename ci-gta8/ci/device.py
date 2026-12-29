# SPDX-License-Identifier: Apache-2.0
"""Turn the pinned LTE input into a deterministic, SM-X205-only source overlay."""
from pathlib import Path
import hashlib
import json
import os
import shutil
import sys

ROOT = Path(__file__).resolve().parents[2]
LOCK = json.loads((ROOT / "config/source.json").read_text())
DEVICE = Path("device/samsung/gta8")
VENDOR = Path("vendor/samsung/gta8")


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def digest(p):
    with p.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def edit(path, old, new):
    txt = path.read_text()
    check(txt.count(old) == 1, f"Unexpected context in {path.name}")
    path.write_text(txt.replace(old, new))


def prepare(base, out):
    record = json.loads((base / "inputs.json").read_text())
    check(record["sha256"] == LOCK["upstream_sha256"], "OTA digest")
    if os.getenv("STAGE", "plan") == "plan":
        check(record["cms_integrity"] is True, "The plan must verify the embedded certificate")
    else:
        check(record["verification"] == "pinned-sha256", "Expected the calibrated worker verification")
    check(record["verified_paths"] == LOCK["blob_count"], "Incomplete hardware")
    check(record["device_commit"] == LOCK["device_commit"], "Wrong tree")
    tree, vendor = out / DEVICE, out / VENDOR
    for part in [DEVICE, VENDOR]:
        shutil.copytree(base / "android" / part, out / part, symlinks=True,
                        ignore=shutil.ignore_patterns(".git", "__pycache__", ".repo", "*.pyc"))
    check(digest(tree / "prebuilts/Image") == LOCK["kernel_sha256"], "Kernel mismatch")
    check((tree / "prebuilts/dtb.img").is_file(), "Missing DTB")
    check((vendor / "Android.bp").stat().st_size > 0, "Missing vendor modules")
    check((vendor / "gta8-vendor.mk").stat().st_size > 0, "Missing vendor Make files")
    # Use Android's signed IMAGES/vbmeta.img rather than the upstream custom RADIO rule.
    # Build only the LTE X205 flavor. Never modify the contents of a signed partition.
    android_board = tree / "AndroidBoard.mk"
    android_board.write_text('LOCAL_PATH := $(call my-dir)\n$(call add-radio-file,variants/gta8_model.sh)\n')
    for path in (tree / "prebuilts/generate_vbmeta", tree / "variants/x207.zip"):
        if path.is_dir():
            shutil.rmtree(path)
        elif path.is_file():
            path.unlink()
    makefile = tree / "lineage_gta8.mk"
    edit(tree / "device.mk", "PRODUCT_BUILD_VBMETA_IMAGE := false", "PRODUCT_BUILD_VBMETA_IMAGE := true")
    # Match the source-built CPython bootstrap used by the selected host tools.
    with (tree / "BoardConfig.mk").open("a") as f:
        f.write("\n$(call soong_config_set,cpython3,force_build_host,true)\n")
    edit(makefile, "TARGET_OTA_ASSERT_DEVICE := gta8,gta8tur,gta8wifi", "TARGET_OTA_ASSERT_DEVICE := gta8")
    board = (tree / "BoardConfig.mk").read_text()
    check("BOARD_AVB_ENABLE := true" in board and "AB_OTA_UPDATER := false" in board, "Expected AVB and block OTA")
    check("PRODUCT_BUILD_VBMETA_IMAGE := true" in (tree / "device.mk").read_text(), "Missing Android vbmeta target")
    hook = tree / "releasetools.py"
    old = hook.read_text()
    check("FullOTA_InstallBegin" in old and "FullOTA_InstallEnd" in old, "Missing OTA hooks")
    before, _, _ = old.partition("def FullOTA_InstallEnd(info):")
    before = before.replace(' == "x205" || read_file("/tmp/gta8_model") == "x207"', ' == "x205"')
    before = before.replace("Model SM-X205/SM-X207 could not be identified", "Expected SM-X205")
    check(' == "x205"' in before and '"x207"' not in before and 'abort(' in before, "Installer model check")
    hook.write_text(before + '''def FullOTA_InstallEnd(info):
    data = info.input_zip.read("IMAGES/vbmeta.img")
    if len(data) < 256 or data[:4] != b"AVB0" or int.from_bytes(data[120:124], "big") != 0:
        raise ValueError("Expected standard verified boot metadata with flags zero")
    if int.from_bytes(data[28:32], "big") == 0:
        raise ValueError("Missing AVB signature")
    common.ZipWriteStr(info.output_zip, "vbmeta.img", data)
    info.script.AppendExtra('package_extract_file("vbmeta.img", "/dev/block/by-name/vbmeta");')
''')
    compile(hook.read_text(), "releasetools.py", "exec")
    entries = {}
    for folder in (tree, vendor):
        for f in sorted(folder.rglob("*")):
            if f.is_symlink():
                check(f.resolve().is_relative_to(folder), "Unexpected link outside hardware input")
            if f.is_file():
                entries[str(f.relative_to(out))] = digest(f)
    h = hashlib.sha256(json.dumps(entries, sort_keys=True).encode()).hexdigest()
    record.update(device="SM-X205", hardware_tree_sha256=h, files=len(entries),
                  dtb_sha256=digest(tree / "prebuilts/dtb.img"), avb_policy="standard signed flags zero")
    (out / "receipt.json").write_text(json.dumps(record, sort_keys=True, indent=2) + "\n")


if __name__ == "__main__":
    prepare(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve())
