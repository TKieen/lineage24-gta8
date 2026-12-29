#!/usr/bin/env python3
"""Size Android 17 build inputs using isolated Git checkouts. Never run fetched code."""
from pathlib import Path
from xml.etree import ElementTree as ET
import json
import os
import shutil
import signal
import subprocess
import tempfile
import time

GIB = 1 << 30
ROOT = Path(__file__).resolve().parents[1]
PLAN = json.loads((ROOT / "config/source.json").read_text())
TEMP = Path(os.environ["RUNNER_TEMP"])
START = time.monotonic()
DEADLINE = START + 22 * 60
MIN_FREE = 8 * GIB
PROFILE = os.environ.get("SAMPLE_PROFILE", "linux")
# The cp2a release selects r584948b. Stable llvm-binutils symlinks also use r584948.
# This measures candidate inputs, not buildability or a complete dependency closure.
REDUCED = {
    "prebuilts/clang/host/linux-x86": [
        "clang-r584948b", "clang-r584948", "clang-stable", "llvm-binutils-stable",
        "soong", "embedded-sysroots", "profiles", "mlgo-models"
    ],
    "prebuilts/rust-toolchain/linux-x86": ["1.93.1", "stable"],
    "prebuilts/jdk/jdk21": ["linux-x86"],
    "prebuilts/build-tools": ["common", "linux-x86", "linux_musl-x86", "path", "sysroots"],
}
SAMPLE = [
    "prebuilts/build-tools", "prebuilts/go/linux-x86",
    "prebuilts/clang/host/linux-x86", "prebuilts/sdk",
    "prebuilts/rust-toolchain/linux-x86", "prebuilts/ndk",
    "prebuilts/misc", "prebuilts/jdk/jdk21",
]


def report(s):
    print(s, flush=True)
    with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as f:
        print(s, file=f)


def free():
    return shutil.disk_usage(TEMP).free


def bounded(args, seconds=360):
    end = min(DEADLINE, time.monotonic() + seconds)
    with subprocess.Popen(args, stdin=subprocess.DEVNULL, start_new_session=True) as p:
        while p.poll() is None:
            if free() < MIN_FREE or time.monotonic() > end:
                try:
                    os.killpg(p.pid, signal.SIGTERM)
                    p.wait(5)
                except subprocess.TimeoutExpired:
                    os.killpg(p.pid, signal.SIGKILL)
                    p.wait()
                except ProcessLookupError:
                    pass
                raise RuntimeError("Reached the temporary space or time budget")
            time.sleep(0.5)
        if p.returncode:
            raise RuntimeError(f"{args[0]} exited with {p.returncode}")


def usage(path, omit_git=False):
    cmd = ["du", "-sx", "-B1"]
    if omit_git:
        cmd.append("--exclude=.git")
    return int(subprocess.check_output(cmd + [str(path)]).split()[0])


def describe(path, node, tag):
    if node.get("remote") != "aosp" or node.get("name") != "platform/" + path:
        raise ValueError(f"Unexpected origin: {path}")
    if node.get("revision", tag) != tag or "notdefault" in node.get("groups", "").split(","):
        raise ValueError(f"Unexpected manifest entry: {path}")
    url = "https://android.googlesource.com/" + node.get("name")
    start = time.monotonic()
    with tempfile.TemporaryDirectory(dir=TEMP, prefix="gta8-input-") as stage:
        checkout = Path(stage) / "tree"
        sqfs = Path(stage) / "sample.sqfs"
        includes = REDUCED.get(path, []) if PROFILE == "linux" else []
        extra = ["--filter=blob:none"] if includes else []
        bounded(["git", "-c", "http.version=HTTP/1.1", "-c", "pack.threads=2",
                 "clone", *extra, "--depth=1", "--single-branch", "--no-checkout", "--no-tags",
                 "-b", tag.removeprefix("refs/tags/"), url, str(checkout)], seconds=720)
        commit = subprocess.check_output(["git", "-C", checkout, "rev-parse", "HEAD"], text=True).strip()
        print("Git commit", path, commit, flush=True)
        if includes:
            bounded(["git", "-C", checkout, "config", "http.version", "HTTP/1.1"])
            # Set sparse patterns before the first checkout to avoid materializing other versions.
            bounded(["git", "-C", checkout, "config", "core.sparseCheckout", "true"])
            bounded(["git", "-C", checkout, "config", "core.sparseCheckoutCone", "true"])
            patterns = ["/*", "!/*/"] + ["/" + folder + "/" for folder in includes]
            (checkout / ".git/info/sparse-checkout").write_text("\n".join(patterns) + "\n")
        bounded(["git", "-C", checkout, "checkout", "-q", "--detach", "HEAD"], seconds=720)
        if includes and not (checkout / includes[0]).is_dir():
            raise RuntimeError("Selected version missing")
        git = usage(checkout / ".git")
        tree = usage(checkout, True)
        if tree > free() - MIN_FREE:
            raise RuntimeError("Insufficient scratch space to measure compression")
        largest = sorted([(usage(p), p.name) for p in checkout.iterdir()
                          if not p.is_symlink() and p.is_dir() and p.name != ".git"], reverse=True)
        print("Top folders (bytes)", path, json.dumps(largest[:12]), flush=True)
        bounded(["mksquashfs", checkout, sqfs, "-noappend", "-no-progress", "-quiet",
                 "-processors", "2", "-comp", "zstd", "-Xcompression-level", "2",
                 "-b", "256K", "-e", ".git"])
        compressed = usage(sqfs)
        elapsed = round(time.monotonic() - start)
        print("MEASURED", json.dumps(dict(path=path, commit=commit, profile=PROFILE, git=git, tree=tree,
                                         squashfs=compressed, seconds=elapsed)), flush=True)
        return git, tree, compressed, elapsed


def measure():
    url = ("https://raw.githubusercontent.com/LineageOS/android/" +
           PLAN["manifest_commit"] + "/default.xml")
    manifest = ET.fromstring(subprocess.check_output(["curl", "-fsSL", "--retry", "3", url]))
    tag = manifest.find("remote[@name='aosp']").get("revision")
    if tag != "refs/tags/android-17.0.0_r1":
        raise ValueError("Unexpected AOSP release")
    selection = list(REDUCED) if PROFILE == "linux" else SAMPLE
    report(f"### Size study of selected Android 17 inputs ({PROFILE})")
    report(f"Fresh scratch space: {free()/GIB:.2f} GiB. Temporary checkouts are removed one at a time.")
    report("The final column uses a read-only SquashFS image with Zstd level 2. No image is mounted or uploaded.\n")
    report("|Path|Git depth 1 (GiB)|Files (GiB)|SquashFS (GiB)|")
    report("|---|---:|---:|---:|")
    results = []
    failures = []
    for name in selection:
        if time.monotonic() > DEADLINE or free() < MIN_FREE:
            break
        try:
            node = manifest.find("project[@path='" + name + "']")
            record = describe(name, node, tag)
            results.append(record)
            report("|" + name + "|" + "|".join(f"{v/GIB:.3f}" for v in record[:3]) + "|")
        except (RuntimeError, subprocess.CalledProcessError) as exc:
            print(f"::warning::{name} was excluded: {exc}", flush=True)
            failures.append(name)
            if len(failures) >= 3:
                break
    git, tree, sqfs = (sum(row[i] for row in results) for i in range(3))
    report(f"|**Total for {len(results)}/{len(selection)}**|{git/GIB:.3f}|{tree/GIB:.3f}|{sqfs/GIB:.3f}|")
    report(f"\nGit plus files: {(git+tree)/GIB:.3f} GiB. Elapsed: {time.monotonic()-START:.0f} seconds.")
    report("Excluded projects, generated files, compiler intermediates and OTA packaging are outside these totals.")
    if len(results) != len(selection):
        raise SystemExit("Incomplete sample. See the rows that finished.")


if __name__ == "__main__":
    measure()
