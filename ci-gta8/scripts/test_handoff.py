#!/usr/bin/env python3
"""Bounded synthetic transfer checks for the GitHub Linux audit; no Android build."""
import os
from pathlib import Path
import tempfile
from unittest.mock import patch

import graph_cache
import handoff
import plan
import stage


def check(condition, label):
    if not condition:
        raise ValueError(label)


def bundle_paths(folder):
    # An Android graph can hand off paths whose aggregate length greatly
    # exceeds ARG_MAX. No need to create a quarter-million test files.
    count = 200_000
    paths = [f"soong/.intermediates/frameworks/example/arm64/obj/{n}.o" for n in range(count)]
    with patch.object(stage.subprocess, "run") as invocation:
        stage.tar_paths(folder, folder / "unused.tar.zst", paths)
    args = invocation.call_args
    check("--files-from=-" in args.args[0], "Unexpected transfer transport")
    check(args.kwargs["input"].count(b"\0") == count, "Lost one or more export paths")
    check(len(args.kwargs["input"]) > 2**23, "Unexpectedly small stress input")
    print(f"PASS {count:,} length-delimited export names")
    # The real graph is much less regular. Exercise the projection separately.
    ninja = folder / "test.ninja"
    entry = "test.ninja"
    selected, rules = set(), {"copy"}
    with ninja.open("w") as f:
        print("rule copy\n  command = cp $in $out", file=f)
        for n, path in enumerate(paths):
            name = plan.BUILD + path
            print(f"build {name}: copy raw/{n}.cc", file=f)
            if n % 3 == 0:
                selected.add(name)
    projected = folder / "manifests"
    plan.project_manifests(folder, entry, projected, selected, rules)
    lines = sum(line.startswith("build ") for line in (projected / entry).read_text().splitlines())
    check(lines == len(selected), "Projection lost or added commands")
    print(f"PASS {lines:,} of {count:,} synthetic Ninja actions selected")


def selective_restore(folder):
    origin = folder / "origin"
    item = "target/product/gta8/vendor/lib64/"
    base = origin / item
    base.mkdir(parents=True)
    (base / "libreal.so").write_bytes(b"sample")
    (base / "libreal.so").chmod(0o755)
    (base / "link.so").symlink_to("libreal.so")
    (base / "libguest.so").symlink_to("/apex/com.android.test/lib64/libguest.so")
    (base / "librelative.so").symlink_to("../../../apex/com.android.test/lib64/librelative.so")
    (base / "do not transfer").write_text("not selected")
    (base / "selected file").write_text("selected")
    take = [item + f for f in ("link.so", "libreal.so", "libguest.so", "librelative.so", "selected file")]
    main = folder / "selected.tar.zst"
    stage.tar_paths(origin, main, take+[item+"do not transfer"])
    work = folder / "work"
    dest = work / "soong-avd-probe"
    with main.open("rb") as f:
        handoff.stream_tar(f, dest, take)
    check((dest / item / "link.so").is_symlink(), "Lost symlink")
    check((dest / item / "link.so").read_bytes() == b"sample", "Lost link target")
    check(os.access(dest / item / "libreal.so", os.X_OK), "Lost execute permission")
    check(not (dest / item / "do not transfer").exists(), "Unselected file restored")
    check((dest / item / "selected file").read_text() == "selected", "Space in name")
    stage.register_guest_links(work, take)
    phony = (work / "stage.ninja").read_text()
    check("libguest.so: phony" in phony and "librelative.so: phony" in phony, "Missing guest link rules")
    check("link.so: phony" not in phony, "Host-resolvable .so was hidden")
    empty = folder / "empty.tar.zst"
    stage.tar_paths(origin, empty, [])
    check(empty.stat().st_size > 0, "Empty export set cannot be transferred")
    print("PASS tar/zstd, symlinks, empty exports, file modes and selected members")


def checkpoint(folder):
    src = folder / "snapshot"
    cache = folder / "graph-cache"
    restored = folder / "restored"
    (src / "manifests").mkdir(parents=True)
    members = ["configured.tar.zst", "graph.dot", "validations.txt", f"manifests/{stage.ENTRY}"]
    for name in members:
        (src / name).write_text(name)
    with patch.object(graph_cache, "ROOT", folder):
        receipt = folder / "out/hardware/receipt.json"
        receipt.parent.mkdir(parents=True)
        receipt.write_text('{"hardware_tree_sha256":"test-A"}')
        label = graph_cache.identity()
        receipt.write_text('{"hardware_tree_sha256":"test-B"}')
        changed = graph_cache.identity()
    graph_cache.save(cache, label, src, members, stage.tar_paths)
    check(not graph_cache.restore(cache, changed, restored, stage.ENTRY), "Unexpected hardware accepted")
    check(graph_cache.restore(cache, label, restored, stage.ENTRY), "Missed matching checkpoint")
    check(all((restored / member).read_text() == member for member in members), "Lost graph data")
    (cache / "graph.tar.zst").write_bytes(b"damaged")
    check(not graph_cache.restore(cache, label, restored, stage.ENTRY), "Damaged checkpoint accepted")
    print("PASS graph checkpoint identity and integrity")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as td:
        folder = Path(td)
        with patch.object(handoff, "STATE", folder):
            bundle_paths(folder)
            selective_restore(folder)
            checkpoint(folder)
