#!/usr/bin/env python3
"""Stage a clean build in runner scratch space. No private device data."""
import argparse
import json
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from zipfile import ZipFile

import brotli
from dissect.extfs import ExtFS
from dissect.extfs.exceptions import FileNotFoundError as Missing
from verify_ota import CFG, digest, need, inspect


def download(url, path, expected):
    subprocess.run(["curl", "--fail", "--silent", "--show-error", "--location",
                    "--proto", "=https", "--retry", "3", "-o", str(path), url], check=True)
    need(digest(path) == expected, f"Invalid hash for {path.name}")


def checkout(url, ref, dest):
    need(re.fullmatch("[a-f0-9]{40}", ref), "A fixed SHA is required")
    dest.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(dest)], check=True)
    for args in [["remote", "add", "origin", url], ["fetch", "--no-tags", "--depth=1",
                  "origin", ref], ["checkout", "--quiet", "--detach", ref]]:
        subprocess.run(["git", *args], cwd=dest, check=True)
    actual = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=dest, text=True).strip()
    need(actual == ref, "Wrong checkout")


def image(z, out):
    # This baseline is a full, not incremental, block OTA. Only 'new' consumes bytes.
    ops = z.read("dynamic_partitions_op_list").decode()
    count, = re.findall(r"^resize vendor ([0-9]+)$", ops, re.M)
    size = int(count)
    need(size == 1030258688, "Unexpected vendor extent")
    lines = z.read("vendor.transfer.list").decode().splitlines()
    need(lines[0] == "4" and lines[2:4] == ["0", "0"], "Stashed blocks unsupported")
    out.truncate(size)
    decoder, pending, written = brotli.Decompressor(), b"", 0
    with z.open("vendor.new.dat.br") as src:
        for line in lines[4:]:
            op, runs = line.split()
            need(op in {"new", "zero", "erase"}, "Not a full block image")
            ranges = list(map(int, runs.split(",")))
            need(ranges[0] == len(ranges)-1 and ranges[0] % 2 == 0, "Invalid transfer")
            if op != "new":
                continue
            for a, b in zip(ranges[1::2], ranges[2::2]):
                need(0 <= a < b and b*4096 <= size, "Invalid extent")
                out.seek(a*4096)
                left = (b-a)*4096
                while left:
                    while not pending:
                        chunk = src.read(65536)
                        need(chunk, "Truncated vendor data")
                        pending = decoder.process(chunk)
                    n = min(left, len(pending))
                    out.write(pending[:n])
                    pending = pending[n:]
                    left -= n
                    written += n
        while chunk := src.read(65536):
            pending += decoder.process(chunk)
        need(not pending and decoder.is_finished() and 0 < written <= size, "Extra vendor data")
    out.seek(0)


def extract(ota, tree, dump):
    dest = dump / "vendor"
    dest.mkdir(parents=True)
    entries = []
    for line in (tree / "proprietary-files.txt").read_text().splitlines():
        path = line.strip().split(";")[0]
        if not path or path.startswith("#"):
            continue
        need(path.startswith("vendor/") and not {"", ".", ".."}.intersection(path.split("/")),
             "Unexpected blob entry")
        entries.append(path)
    need(len(set(entries)) == len(entries) == CFG["blob_count"], "Blob list changed")
    count, fallback = 0, 0
    with tempfile.TemporaryFile(dir=dump.parent) as raw:
        with ZipFile(ota) as z:
            image(z, raw)
        fs = ExtFS(raw)
        build = fs.get("/build.prop").open().read().decode()
        for prop in ["ro.product.vendor.model=SM-X205", "ro.product.vendor.device=gta8"]:
            need(prop in build.splitlines(), "Unexpected vendor identity")
        for path in entries:
            target = dump / path
            target.parent.mkdir(parents=True, exist_ok=True)
            try:
                node = fs.get("/" + path.removeprefix("vendor/"))
            except Missing:
                if path != "vendor/lib/libwapi.so":
                    raise
                download(CFG["wapi_url"], target, CFG["wapi_sha256"])
                fallback += 1
            else:
                with target.open("xb") as out:
                    shutil.copyfileobj(node.open(), out)
            if path == "vendor/lib/libwapi.so":
                need(digest(target) == CFG["wapi_sha256"], "Unexpected libwapi.so")
            if path.startswith("vendor/bin/"):
                target.chmod(0o755)
            count += 1
    return {"verified_paths": count, "ota_paths": count - fallback, "supplemental_paths": fallback}


def stage(base, pinned_only=False):
    base.mkdir(parents=True, exist_ok=False)
    tree = base / "android/device/samsung/gta8"
    checkout(CFG["device_url"], CFG["device_commit"], tree)
    need(digest(tree / "prebuilts/Image") == CFG["kernel_sha256"], "Kernel mismatch")
    ota = base / CFG["upstream_url"].split("/")[-1]
    download(CFG["upstream_url"], ota, CFG["upstream_sha256"])
    if pinned_only:
        # Workers consume the same immutable input as the plan. The entire
        # download has just been checked by SHA-256, never by filename alone.
        need(ota.stat().st_size == CFG["upstream_bytes"], "Wrong archive length")
        report = {"kind": "upstream", "sha256": CFG["upstream_sha256"],
                  "bytes": ota.stat().st_size, "cms_integrity": None,
                  "verification": "pinned-sha256"}
    else:
        report = inspect(ota, True)
    print("Verified the pinned upstream release and tree", flush=True)
    report.update(extract(ota, tree, base / "dump"))
    report.update(device_commit=CFG["device_commit"], kernel_sha256=CFG["kernel_sha256"])
    (base / "inputs.json").write_text(json.dumps(report, indent=2)+"\n")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("base", type=Path)
    parser.add_argument("--pinned-only", action="store_true", help="Skip redundant full scans on dependent jobs only")
    args = parser.parse_args()
    stage(args.base.resolve(), args.pinned_only)
