# SPDX-License-Identifier: GPL-2.0
"""Apply K4 to the pinned K3 source, keeping the clocks and cooling unchanged."""
from pathlib import Path

from a75 import replace_once


def tune_a75():
    sched = Path("kernel/sched")
    walt = sched / "walt"
    header = walt / "walt_smart.h"
    old = "bool walt_pipeline_active(void);"
    header.write_text(replace_once(header.read_text(), old, old + """
struct cpufreq_policy;
unsigned int dxj5_a75_request(struct cpufreq_policy *policy, unsigned int normal);"""))
    smart = walt / "walt_smart.c"
    body = smart.read_text()
    code = Path(__file__).with_name("sustained.c").read_text().rstrip()
    begin = "static void smart_eval(struct work_struct *work)\n{"
    body = replace_once(body, begin, code + "\n\n" + begin + "\n\tbool a75_busy;")
    body = replace_once(body, "\tread_ipc();", "\ta75_busy = dxj5_a75_sample();\n\tread_ipc();")
    body = replace_once(body, "set_reason(cl, R_SUSTAINED, sustained);",
                        "set_reason(cl, R_SUSTAINED, sustained || (cl == 1 && a75_busy));")
    smart.write_text(body)
    # Only affect the K3 default governor. WALT remains the load tracker.
    gov = sched / "cpufreq_schedutil.c"
    body = replace_once(gov.read_text(), '#include "sched.h"',
                        '#include "sched.h"\n#ifdef CONFIG_SCHED_WALT\n#include "walt/walt_smart.h"\n#endif')
    needle = "freq = div64_u64((u64)((int)freq + freq_margin) * (u64)util, max);"
    body = replace_once(body, needle, needle + """
#ifdef CONFIG_SCHED_WALT
	freq = dxj5_a75_request(policy, freq);
#endif""")
    gov.write_text(body)
