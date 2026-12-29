# SPDX-License-Identifier: Apache-2.0
"""Small fixtures for the SM-X205 Ninja plan. No source checkout or compiler."""
import ast
import os
from pathlib import Path
import subprocess
from unittest import TestCase, main, mock

from test_gta8_plan import example, p


def add(g, name, *deps, rule="copy"):
    node = max(g.rules, default=-1) + 1
    g.rules[node] = rule
    g.inputs[node] = set(deps)
    g.outputs[node] = {name}
    g.producer[name] = node
    return node


def remove(g, name):
    node = g.producer.pop(name)
    for table in (g.rules, g.inputs, g.outputs):
        table.pop(node)
    for files in g.inputs.values():
        files.discard(name)


def collision():
    g = example(images=False, root=False)
    deps = g.inputs[g.producer[p.TARGET_FILES]]
    # Keep both 3-step chains in the final third of the weighted graph.
    earlier = p.PRODUCT + "vendor/etc/build.prop"
    for i in range(37):
        name = p.PRODUCT + f"system/etc/fixture-{i}"
        add(g, name, earlier)
        deps.add(name)
    gen = p.BUILD + "soong/.intermediates/"
    anchor = p.PRODUCT + "system/etc/fixture-0"
    path1 = gen + "frameworks/base/f1"
    path2 = gen + "frameworks/base/f2"
    app = gen + "packages/apps/A/first.apk"
    add(g, path1, anchor)
    add(g, path2, path1)
    add(g, app, path2)
    deps.add(app)
    right = anchor
    for i in range(3):
        path = gen + f"packages/apps/B/b{i}"
        add(g, path, right)
        right = path
    deps.add(right)
    return g, app, right


class Projection(TestCase):
    def test_empty_handoff_tar_invocation(self):
        # Exercise argument creation without running any builder or packer.
        script = Path(p.__file__).with_name('stage.py')
        fn = next(node for node in ast.parse(script.read_text()).body
                  if isinstance(node, ast.FunctionDef) and node.name == "tar_paths")
        env = dict(os=os, Path=Path, subprocess=subprocess, safe_output=p.safe_output)
        exec(compile(ast.Module([fn], type_ignores=[]), str(script), "exec"), env)
        with mock.patch.object(subprocess, "run") as run:
            env["tar_paths"](script.parent, "empty.tar.zst", [], extract=True)
            run.assert_not_called()
            env["tar_paths"](script.parent, "empty.tar.zst", [])
            run.assert_called_once()
            self.assertIn("--files-from=-", run.call_args.args[0])
            self.assertEqual(run.call_args.kwargs["input"], b"")

    def test_included_fragment_reaches_worker(self):
        from tempfile import TemporaryDirectory
        with TemporaryDirectory() as folder:
            root = Path(folder)
            entry = "combined-lineage_gta8.ninja"
            rel = "soong/outputs.generated"
            (root / "soong").mkdir()
            (root / entry).write_text(f"subninja {p.BUILD}{rel}\n")
            (root / rel).write_text(f"rule copy\n  command = cp $in $out\nbuild {p.OTA}: copy input\n")
            p.project_manifests(root, entry, root / "projected", {p.OTA}, {"copy"})
            p.select_stage(root / "projected", root / "worker", {p.OTA}, entry)
            self.assertIn("build " + p.OTA, (root / "worker/manifests" / rel).read_text())

    def test_escaped_absolute_ninja_paths(self):
        a = p.BUILD + "x y:x$z"
        line = f"build {p.ninja_path(a)} | {p.OTA}: rule input"
        self.assertEqual(p.build_outputs(line), [a, p.OTA])
        self.assertEqual(p.ninja_include("subninja " + p.BUILD + "soong/build.ninja"),
                         "soong/build.ninja")
        with self.assertRaises(ValueError):
            p.ninja_include("include /elsewhere.ninja")

    def test_same_lane_name_in_different_waves(self):
        g, app, right = collision()
        report, selected = p.plan(g, set())
        left_name, = [s for s, files in selected.items() if app in files]
        right_name, = [s for s, files in selected.items() if right in files]
        self.assertNotEqual(left_name, right_name, "Framework lane collided with products lane")
        self.assertEqual(report["stages"][left_name]["wave"], "framework-products")
        self.assertEqual(report["stages"][right_name]["wave"], "framework")

    def test_partitions_are_optional_when_add_img_packages_in_place(self):
        g = example(images=False, root=False)
        for name in ("cache.img", "ramdisk.img"):
            remove(g, p.PRODUCT + name)
        report, selected = p.plan(g, set())
        self.assertFalse(report["matrices"].get("partitions"))
        self.assertTrue({p.TARGET_FILES, p.OTA, p.RECOVERY_SETUP} <= selected["image"])

    def test_staging_ancestors_are_limited_to_target_files_inputs(self):
        g = example()
        path = p.PRODUCT + "vendor/lib64/test.so"
        add(g, path, "vendor/samsung/gta8/proprietary/lib64/test.so")
        g.inputs[g.producer[p.PRODUCT+"vendor.img"]].add(path)
        other = p.PRODUCT + "system/lib64/not-in-ota.so"
        add(g, other, "unrelated-validation.cpp")
        report, selected = p.plan(g, {other})
        payload = {item for group in report["stages"]["image"]["parents"].values() for item in group}
        self.assertIn(path.removeprefix(p.BUILD), payload)
        self.assertNotIn(other.removeprefix(p.BUILD), payload)
        self.assertNotIn(p.TARGET_FILES.removeprefix(p.BUILD), payload)
        self.assertNotIn(p.RECOVERY_SETUP.removeprefix(p.BUILD), payload)
        self.assertIn(other, set.union(*selected.values()))

    def test_missing_import_fails_at_plan_time(self):
        g = example(images=True, root=True)
        report, selected = p.plan(g, set())
        p.audit_stages(g, report, selected, set())
        for group in report["stages"]["image"]["parents"].values():
            src = (p.PRODUCT + "vendor.img").removeprefix(p.BUILD)
            if src in group:
                group.remove(src)
                break
        else:
            self.fail("Fixture vendor.img handoff not found")
        with self.assertRaisesRegex(ValueError, "Uncovered"):
            p.audit_stages(g, report, selected, set())

    def test_marker_with_wrong_model_rejected(self):
        g = example()
        node = g.producer[p.OTA]
        g.inputs[node] = {p.TARGET_FILES.replace("gta8", "gta8wifi")}
        with self.assertRaisesRegex(ValueError, "target_files"):
            p.plan(g, set())

    def test_propagate_ndk_headers_when_the_stamp_is_in_a_later_wave(self):
        g = example(images=True, root=True, ndk=True)
        g.inputs[g.producer[p.TARGET_FILES]].add(p.BUILD + p.NDK_HEADERS_STAMP)
        header = p.BUILD + p.NDK_INCLUDE + "stdio.h"
        plan, selected = p.plan(g, set())
        p.audit_stages(g, plan, selected, set())
        self.assertTrue(header in selected["image"] or any(
            header.removeprefix(p.BUILD) in paths
            for paths in plan["stages"]["image"]["parents"].values()
        ))

    def test_validation_stage_without_consumers(self):
        g = example(images=True)
        marker = p.BUILD+"host/linux-x86/bin/validation.stamp"
        add(g, marker, "external/foo/check.cc", rule="check")
        report, selection = p.plan(g, {marker})
        stage, = [name for name, files in selection.items() if marker in files]
        self.assertFalse(report["stages"][stage]["exports"])
        self.assertNotIn("install", report["matrices"])

    def test_inline_phony_inputs(self):
        g = example(images=True)
        phony = p.BUILD+"alias"
        artifact = p.PRODUCT+"vendor/lib64/plugin.so"
        add(g, artifact, "source/plugin.c")
        add(g, phony, artifact, rule="phony")
        g.inputs[g.producer[p.TARGET_FILES]].add(phony)
        rpt, selected = p.plan(g, set())
        p.audit_stages(g, rpt, selected, set())
        self.assertIn(phony, selected['image'])


if __name__ == "__main__":
    main()
