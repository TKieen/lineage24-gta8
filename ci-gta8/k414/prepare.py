# SPDX-License-Identifier: GPL-2.0
"""Layer the DXJ5 changes on a fresh pinned Extended source checkout in CI."""
import sys
from pathlib import Path

here = Path(__file__).resolve().parent
if len(sys.argv) != 2 or sys.argv[1] not in ("gpu950", "a75-2184-gpu950"):
    raise SystemExit("Unknown kernel variant")
mali = Path("drivers/sprd_modules/mali_gondul/platform/sharkl5Pro/mali_kbase_config_sharkl5Pro.c")
src = mali.read_text()
# The GPU resumes with the previously selected hardware mux, not an OPP ordinal.
old = "gpu_dvfs_ctx.dvfs_index_cfg.args[1], gpu_dvfs_ctx.cur_index);"
assert src.count(old) == 1
src = src.replace(old, old.replace("gpu_dvfs_ctx.cur_index", "min(gpu_dvfs_ctx.cur_index, 4)"))
a = src.index("int kbase_platform_set_freq_volt(int freq, int volt)\n")
assert src[a:].strip().endswith("}\n#endif")
mali.write_text(src[:a] + (here/"gpu.c").read_text().rstrip() + "\n#endif\n")
dts = Path("arch/arm64/boot/dts/sprd/sharkl5Pro.dtsi").read_text()
for freq in (850000, 900000, 950000):
    assert f"{freq} 800000 8 1" in " ".join(dts.split())
# Match the six stock CPU/SCU/peripheral temperature thresholds, including hot-bin names.
base = Path("arch/arm64/boot/dts/sprd")
common = base/"ums512.dtsi"
t = common.read_text()
assert t.count("sprd,cpufreq-temp-threshold = <75>") == 6
common.write_text(t.replace("sprd,cpufreq-temp-threshold = <75>", "sprd,cpufreq-temp-threshold = <65>"))
soc = base/"ums512-t618dvfs.dtsi"
t = soc.read_text()
assert t.count("-75 =") == 22 and "-65 =" not in t
soc.write_text(t.replace("-75 =", "-65 ="))
if sys.argv[1] == "a75-2184-gpu950":
    from a75 import enable_a75
    enable_a75(soc)
