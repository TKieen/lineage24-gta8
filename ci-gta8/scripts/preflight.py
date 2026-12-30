#!/usr/bin/env python3
"""Fast offline cross-checks. No Android checkout, network, device or compiler required."""
import ast
import hashlib
import io
import json
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys
import tarfile
from tempfile import TemporaryDirectory

import handoff
import plan
import source_inputs
import stage
import warm_tools
from target import ABI, IMAGE, ROOT, TARGET

REPO = ROOT.parent
problems = []


def check(ok, msg):
    if not ok:
        problems.append(msg)


def syntax():
    for base in (ROOT/"ci", ROOT/"scripts", ROOT/"build-common", REPO/"scripts"):
        for p in base.rglob("*.py"):
            try:
                ast.parse(p.read_text(), filename=p.name)
            except SyntaxError as exc:
                problems.append(str(exc))
        for p in base.rglob("*.sh"):
            check(subprocess.run(["bash", "-n", str(p)]).returncode == 0, f"Shell syntax in {p.name}")
    paths = [*(ROOT/"ci").glob("*.sh"), *(ROOT/"scripts").glob("*.sh"), ROOT/"scripts/stage.py"]
    for p in paths:
        for ref in re.findall(r"(?<![\w./-])((?:scripts|ci|tools|configs)/[\w.-]+\.(?:py|sh|kt|java|bp|tsv|xml))\b",p.read_text()):
            if not (ROOT/ref).is_file():
                problems.append(f"{p.name} references missing file {ref}")
    heap_settings = []
    for line in (ROOT/"patches/lineage/series.tsv").read_text().splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        patch = ROOT/"patches/lineage"/line.split("\t")[-1]
        check(patch.is_file(), f"Missing patch {line}")
        if patch.is_file() and re.search(r"^\+.*GOMEMLIMIT", patch.read_text(), flags=re.M):
            heap_settings.append(patch.name)
    check(len(heap_settings) == 1, f"Expected one Soong heap patch, got {heap_settings}")


def inputs():
    projects = [p for lock in source_inputs.ARCHIVE_LOCKS for p in source_inputs.projects(lock)]
    paths = {str(p.path) for p in projects}
    check(len(projects) == len(paths), "Duplicated input project")
    groups = [
        ["external/dng_sdk","external/libjxl","external/XMP-Toolkit-SDK","external/google-highway",
         "external/brotli","external/skia","external/expat"],
        ["device/generic/goldfish","device/google/cuttlefish","bootable/recovery",
         "bootable/deprecated-ota","hardware/lineage/compat","external/avb","system/update_engine"],
        ["build/make","build/soong","build/blueprint","vendor/lineage","build/release","external/aac"],
    ]
    for group in groups:
        for entry in group:
            check(entry in paths or any(x.startswith(entry+'/') for x in paths), f"Required dependency {entry} absent")
    files = source_inputs.files()
    known = {}
    for item in [*(p.archive for p in projects), *files.values()]:
        check(known.setdefault(item.name,item)==item, f"Conflicting lock for {item.name}")
    jxl = next((p for p in projects if str(p.path)=="external/libjxl"), None)
    check(jxl and jxl.archive.sha256, "libjxl archive hash required because Git submodules are not in codeload")
    print(f"Read {len(projects)} projects and {len(files)} individual input paths.")


def contracts():
    cfg = json.loads((REPO/"config/source.json").read_text())
    check(ABI == "arm64-v8a" and TARGET["lunch"] == f"{cfg['product']}-{cfg['release']}-{cfg['variant']}",
          "Product, ABI or release mismatch")
    check(TARGET["kernel"] == "device/samsung/gta8/prebuilts/Image", "Not the LTE kernel")
    check(IMAGE == handoff.OTA == "lineage_gta8-ota.zip", "Unexpected OTA filename")
    check(plan.OTA == plan.BUILD + stage.IMAGE_OUTPUT.as_posix(), "Ninja and export paths disagree")
    check(plan.TARGET_FILES.endswith("/lineage_gta8-target_files.zip.list"), "Wrong target_files marker")
    runner = (ROOT/"scripts/build.sh").read_text()
    check("otapackage" in runner and "emu_img_zip" not in runner, "Wrong packaging goal")
    check("guest-kernel" not in runner and "kernel-ranchu" not in runner, "Unexpected guest kernel")
    caller = (REPO/".github/workflows/gta8-split.yml").read_text()
    child = (REPO/".github/workflows/gta8-stage.yml").read_text()
    for name in ("plan","prepare","platform","framework-base","framework-core","framework-core-system",
                 "framework","framework-products","components","install","partitions","image","verify"):
        check(f"\n  {name}:" in caller, f"Missing wave {name}")
    for mode in ("source","tools","graph","build"):
        check("bash ci/run-debian.sh "+mode in child and f'"{mode}"' in (ROOT/"scripts/stage.py").read_text(),
              f"Missing container operation {mode}")
    check("contents: write" not in child + caller and "packages: write" not in child + caller,
          "Unexpected write permission")
    check("GH_TOKEN" not in (ROOT/"ci/run-debian.sh").read_text(), "Token forwarding into build")
    check("archive: false" in child, "Final artifact must be a plain OTA")


def archive_layout():
    """Exercise disjoint extraction, delayed links and parent/child ordering."""
    with TemporaryDirectory() as path:
        root = Path(path).resolve()
        tree = root/"source"
        projects = []
        for i, location in enumerate(("a/b/c", "a/sibling", "a/b")):
            filename = f"project-{i}.tar.gz"
            body = location.encode()
            with tarfile.open(root/filename, "w:gz") as f:
                member = tarfile.TarInfo("file")
                member.size = len(body)
                f.addfile(member, io.BytesIO(body))
            item = source_inputs.Download(filename, "https://example.invalid/"+filename,
                                           hashlib.sha256((root/filename).read_bytes()).hexdigest())
            links = ((PurePosixPath("file"), PurePosixPath("linked")),) if i == 0 else ()
            projects.append(source_inputs.Project(PurePosixPath(location), "0"*40, item, False, links))
        source_inputs.checkout(projects, root, tree)
        for p in projects:
            check((tree/p.path/"file").read_text() == str(p.path), f"Invalid checkout of {p.path}")
        check((tree/"linked").read_bytes() == b"a/b/c", "Nested link not materialized")


def cold_and_warm():
    """Prove restore produces the same small fixture without invoking the SDK compiler."""
    with TemporaryDirectory() as path:
        t = Path(path)
        def stub(env, source, openssl):
            for file in (openssl/"openssl-3.5.9/libssl.a",source.parent/"sdk-history/Android.bp",
                         source.parent/"plan-support/host-framework/jarjar.jar"):
                file.parent.mkdir(parents=True,exist_ok=True)
                file.write_bytes(b"fixture")
        def fail(*args):
            raise RuntimeError("Unexpected rebuild on a warm cache hit")
        for index, callback in enumerate((stub,fail)):
            state=t/str(index)
            state.mkdir()
            warm_tools.prepare_tools(t,state,state/"plan-support",state/"source/ssl",callback,{})
            check((state/"sdk-history/Android.bp").read_bytes() == b"fixture", "Lost SDK fixture")
        (t/"out/sdk-cache/sdk/Android.bp").write_bytes(b"changed")
        state=t/"damaged"
        state.mkdir()
        try:
            warm_tools.prepare_tools(t,state,state/"plan-support",state/"source/ssl",fail,{})
        except RuntimeError as exc:
            check("Invalid host support cache" in str(exc),"Wrong failure on corrupt cache")
        else:
            problems.append("Corrupted cache accepted")


if __name__ == "__main__":
    for step in (syntax,inputs,contracts,archive_layout,cold_and_warm):
        try:
            step()
        except Exception as exc:
            problems.append(f"{step.__name__}: {type(exc).__name__}: {exc}")
    if problems:
        for problem in sorted(set(problems)):
            print("::error::"+str(problem).replace("\n"," "))
        sys.exit(1)
    print("Fast checks passed. No Android work was executed.")
