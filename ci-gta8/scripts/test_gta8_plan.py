# SPDX-License-Identifier: Apache-2.0
"""Offline graph regression tests. No downloaded program or Android code is run."""
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, main, mock
import json
import os

if (Path(__file__).resolve().parents[1] / "locks/inputs.json").is_file():
    import plan as p
else:
    # Support testing the scripts in isolation before installing the upstream lock.
    with mock.patch.object(Path, "read_text", return_value=json.dumps(
        {"targets": {"arm64-v8a": {"webview": {}}}}
    )):
        import plan as p


def example(images=True, root=True, ndk=False):
    rules, inputs, outputs, producers = {}, {}, {}, {}

    def action(name, *files, kind="copy"):
        n = len(rules)
        rules[n] = kind
        inputs[n] = set(files)
        outputs[n] = {name}
        producers[name] = n

    tree = p.PRODUCT
    if root:
        action(p.ROOT_SETUP, "system/core/rootdir/init.environ.rc.in")
    if ndk:
        action(p.BUILD + p.NDK_INCLUDE + "stdio.h", "bionic/libc/include/stdio.h")
        action(p.BUILD + p.NDK_HEADERS_STAMP, p.BUILD + p.NDK_INCLUDE + "stdio.h")
    action(tree + "root/init.rc", "system/core/rootdir/init.rc")
    action(tree + "recovery/root/etc/recovery.fstab",
           "device/samsung/gta8/rootdir/etc/recovery.fstab")
    action(tree + "system/etc/build.prop", p.BUILD + "soong/release-config/args-gta8.txt")
    action(tree + "product/etc/build.prop", "device/samsung/gta8/product.prop")
    action(tree + "vendor/etc/build.prop", "device/samsung/gta8/vendor.prop")
    action(tree + "cache.img", "system/core/init")
    action(tree + "ramdisk.img", tree + "root/init.rc", *([p.ROOT_SETUP] if root else []))
    action(p.RECOVERY_SETUP, tree + "ramdisk.img", tree + "recovery/root/etc/recovery.fstab")
    action(tree + "recovery.img", p.RECOVERY_SETUP)
    action(tree + "boot.img", tree + "ramdisk.img", "device/samsung/gta8/prebuilts/Image")
    data = []
    for partition in ("system", "vendor", "product"):
        path = tree + partition + "/etc/build.prop"
        if images:
            # A system image can depend on the ramdisk and recovery patch. The
            # planner must not require a parallel job in the same wave.
            action(tree + partition + ".img", path,
                   *([tree + "recovery.img"] if partition == "system" else []))
            path = tree + partition + ".img"
        data.append(path)
    action(p.TARGET_FILES, tree + "boot.img", tree + "cache.img", tree + "recovery.img", *data)
    action(p.OTA, p.TARGET_FILES, p.HOST + "bin/ota_from_target_files")
    action("otapackage", p.OTA, kind="phony")
    return p.Graph(rules, inputs, outputs, producers)


class TestPhysicalGraph(TestCase):
    def assert_clean(self, result, selected):
        self.assertEqual(result["abi"], "arm64-v8a")
        self.assertEqual(p.PRODUCT, "/mnt/work/soong-avd-probe/target/product/gta8/")
        self.assertTrue(p.OTA.endswith("/lineage_gta8-ota.zip"))
        self.assertIn("partitions", result["matrices"])
        for f in (p.RECOVERY_SETUP, p.TARGET_FILES, p.OTA):
            self.assertIn(f, selected["image"])
        self.assertFalse(result["stages"]["image"]["exports"])
        inherited = set()
        for parent, files in result["stages"]["image"]["parents"].items():
            self.assertTrue(set(files) <= set(result["stages"][parent]["exports"]))
            inherited.update(files)
        for f in ("vendor/etc/build.prop", "product/etc/build.prop", "system/etc/build.prop",
                  "root/init.rc", "recovery/root/etc/recovery.fstab"):
            self.assertIn("target/product/gta8/" + f, inherited)

    def test_dynamic_partitions_and_transitive_recovery(self):
        plan, selected = p.plan(example(), set())
        self.assert_clean(plan, selected)
        self.assertIn("partition-product", selected)
        self.assertIn("partition-vendor", selected)
        self.assertIn(p.PRODUCT + "system.img", selected["image"])
        self.assertIn(p.ROOT_SETUP, selected["image"])
        self.assertIn("soong/release-config/maps_list-gta8.txt",
                      p.graph_configured(example()))

    def test_add_img_to_target_files_builds_images_in_place(self):
        result, selected = p.plan(example(images=False, root=False), set())
        self.assert_clean(result, selected)
        self.assertEqual(result["matrices"]["partitions"], ["partition-boot"])

    def test_no_emulator_zip_or_phony_substitution(self):
        graph = example()
        graph.producer.pop(p.OTA)
        with self.assertRaisesRegex(ValueError, "Missing physical-device packaging"):
            p.plan(graph, set())
        graph = example()
        graph.inputs[graph.producer[p.OTA]].remove(p.TARGET_FILES)
        with self.assertRaisesRegex(ValueError, "expected target_files"):
            p.plan(graph, set())

    def test_check_declared_artifacts_only(self):
        graph = example()
        graph.inputs[graph.producer[p.PRODUCT + "boot.img"]].add(p.OTA)
        with self.assertRaisesRegex(ValueError, "Cycle"):
            p.plan(graph, set())
        for invalid in ("", ".", "/etc/passwd", "obj/../../archive"):
            with self.assertRaises(ValueError):
                p.safe_output(invalid)

    def test_projection_and_validation_schedule(self):
        graph = example()
        check = p.BUILD + "check-elf.stamp"
        n = len(graph.rules)
        graph.rules[n] = "validate"
        graph.producer[check] = n
        graph.inputs[n] = {"device/samsung/gta8/BoardConfig.mk"}
        graph.outputs[n] = {check}
        entry = "combined-lineage_gta8.ninja"
        with TemporaryDirectory(dir=Path(__file__).resolve().parent) as tmp:
            root = Path(tmp)
            lines = ["rule copy", "  command = echo copy", "rule validate",
                     "  command = echo verify"]
            for n, rule in graph.rules.items():
                output = next(iter(graph.outputs[n]))
                marker = f" |@ {check}" if output == p.OTA else ""
                lines.append(f"build {output}: {rule} {' '.join(sorted(graph.inputs[n]))}{marker}")
            (root / entry).write_text("\n".join(lines) + "\n")
            validators, _ = p.scan_manifests(root, entry)
            self.assertEqual(validators[p.OTA], [check])
            result = p.write_plan(graph, {check}, root, entry, root / "pack")
            selected = json.loads((root / "pack/selection.json").read_text())
            self.assertTrue(any(check in paths for paths in selected.values()))
            self.assert_clean(result, selected)
            p.select_stage(root / "pack/manifests", root / "work", set(selected["image"]), entry)
            stage = (root / "work/stage.ninja").read_text()
            self.assertIn("build " + p.OTA + ": ", stage)
            self.assertIn("build " + p.TARGET_FILES + ": ", stage)
            self.assertIn("build aosstudio_stage: phony", stage)

    def test_dot_reader(self):
        graph = p.read_graph(StringIO(
            'digraph ninja {\n"0x1" [label="input"]\n"0x2" [label="output"]\n'
            '"0x1" -> "0x2" [label=" copy"]\n}\n'
        ))
        self.assertEqual(graph.inputs[graph.producer["output"]], {"input"})


if __name__ == "__main__":
    main()
