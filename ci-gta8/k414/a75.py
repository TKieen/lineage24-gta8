# SPDX-License-Identifier: GPL-2.0
"""Optional A75 lab variant. No PMIC, voltage or thermal-limit edits."""
from pathlib import Path
import re


def replace_once(s, old, new):
    if s.count(old) != 1:
        raise ValueError("Unexpected upstream code: " + old)
    return s.replace(old, new)


def enable_a75(soc):
    # MPLL1 PROMETHEUS_DVFS_INDEX5. Stock slot 4 remains available to the hot table.
    hw = Path("drivers/cpufreq/sprd-hwdvfs-archdata.c")
    text = hw.read_text()
    anchor = "static struct mpll_index_tbl ums512_mpll_index_tbl"
    a = text.index("[MPLL1] =", text.index(anchor))
    b = text.index("[MPLL2] =", a)
    block = text[a:b]
    assert "GENREGVALSET(0x38, 0, 0x7, 5)" in block
    assert "GENREGVALSET(0x38, 3, 0x1, 0)" in block
    assert "GENREGVALSET(0x34, 4, 0x7ff, 0x4d)" in block
    reg = Path("include/dt-bindings/soc/sprd,sharkl5pro-regs.h").read_text()
    assert re.search(r"MPLL1_PROMETHEUS_DVFS_INDEX5\s+0x0038\b", reg)
    block = replace_once(block, "GENREGVALSET(0x38, 4, 0x7ff, 0x4d)",
                         "GENREGVALSET(0x38, 4, 0x7ff, 0x54)")
    hw.write_text(text[:a] + block + text[b:])

    # Limit to known T618 bins with a temperature fallback. Keep all other bins
    # and all warm operating points as in the DXJ5 profile.
    text = soc.read_text()
    for chip in (1, 2):
        pos = text.index("&cpufreq_clus1 {")
        a = text.index(f"operating-points-T618-{chip} = <", pos)
        b = text.index(">;", a)
        text = text[:a] + replace_once(text[a:b], "2002000 ", "2184000 ") + text[b:]
        a = text.index(f"big-core-dvfs-tbl-T618-{chip} = <")
        b = text.index(">;", a)
        text = text[:a] + replace_once(text[a:b], "3 0 5 9 5 5 4", "3 0 5 9 5 5 5") + text[b:]
    assert text.count("2184000 ") == 2
    soc.write_text(text)

    # Only permit the experimental slot if the controller reads back its exact
    # frequency divisor and charge-pump setting. Reject the transition on error.
    normal = Path("drivers/cpufreq/sprd-hwdvfs-normal.c")
    body = normal.read_text()
    marker = "static int sprd_mpll_table_init(void *data, u32 mpll_num)"
    body = replace_once(body, marker, "static bool dxj5_slot_ready;\n\n" + marker)
    begin = body.index(marker)
    end = body.index("\n\treturn 0;\n}", body.index("regdata = &en->output[N];", begin))
    body = body[:end] + """
	if (pdev->priv == &ums512_dvfs_private_data && mpll_num == MPLL1) {
		unsigned int slot;

		dxj5_slot_ready = !regmap_read(map, 0x38, &slot) &&
			(slot & 0x7fff) == ((84U << 4) | 5U);
		pr_info("dxj5: A75 slot 5 readback %s\\n",
			dxj5_slot_ready ? "OK" : "failed");
	}
""" + body[end:]
    marker = "clu = pdev->cluster_array[cluster];"
    pos = body.index(marker, body.index("int sprd_cpudvfs_set_target(")) + len(marker)
    body = body[:pos] + """
	if (pdev->priv == &ums512_dvfs_private_data &&
	    cluster == DVFS_CLUSTER_BIG_CORE && hw_map_opp_idx == 6 &&
	    clu->freqvolt[5].freq == 2184000000UL) {
		u32 row = readl(pdev->membase + clu->map_tbl_regs[6]);

		if (!dxj5_slot_ready || ((row >> 12) & 7) != 5 ||
		    (row & 0x1f) != 3)
			return -EIO;
	}
""" + body[pos:]
    normal.write_text(body)
