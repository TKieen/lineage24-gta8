/* SPDX-License-Identifier: GPL-2.0 */
/*
 * SM-X205: supplement scaled WALT demand with elapsed busy time on A75.
 * Sample from smart_eval under get_online_cpus(), not on scheduler hot paths.
 * Each interval is counted once, even when both CPUs are busy.
 */
#define DXJ5_A75_TRIGGER_US 96000U
#define DXJ5_A75_TTL_MS 64U
static unsigned long dxj5_a75_until;

static bool dxj5_a75_sample(void)
{
	static u64 last_us, inactive[2];
	static unsigned int credit_us;
	u64 now_us = div_u64(ktime_get_ns(), NSEC_PER_USEC);
	u64 elapsed = now_us - last_us;
	bool valid = last_us && elapsed >= 1000 && elapsed <= 80000;
	bool loaded = false;
	int cpu;

	last_us = now_us;
	for (cpu = BIG_FIRST_CPU; cpu < BIG_FIRST_CPU + 2; cpu++) {
		int slot = cpu - BIG_FIRST_CPU;
		u64 idle, io, off, previous = inactive[slot];

		inactive[slot] = U64_MAX;
		if (!cpu_online(cpu))
			continue;
		idle = get_cpu_idle_time_us(cpu, NULL);
		io = get_cpu_iowait_time_us(cpu, NULL);
		if (idle == U64_MAX || io == U64_MAX)
			continue;
		off = idle + io;
		inactive[slot] = off;
		if (!valid || previous == U64_MAX || off < previous)
			continue;
		/* I/O waits are not compute demand. Never boost an idle policy. */
		if (off - previous <= elapsed && (off - previous) * 100 <= elapsed * 15)
			loaded = true;
	}

	if (!valid || !READ_ONCE(smart_enable) || READ_ONCE(walt_disabled)) {
		credit_us = 0;
		WRITE_ONCE(dxj5_a75_until, 0);
		return false;
	}
	if (loaded) {
		credit_us = min_t(unsigned int, DXJ5_A75_TRIGGER_US,
				  credit_us + (unsigned int)elapsed);
		if (credit_us >= DXJ5_A75_TRIGGER_US)
			WRITE_ONCE(dxj5_a75_until,
				   jiffies + msecs_to_jiffies(DXJ5_A75_TTL_MS));
	} else {
		credit_us = credit_us > elapsed ? credit_us - (unsigned int)elapsed : 0;
	}
	return READ_ONCE(dxj5_a75_until) &&
		time_before(jiffies, READ_ONCE(dxj5_a75_until));
}

/* The hint expires independently of the workqueue. Never change policy limits. */
unsigned int dxj5_a75_request(struct cpufreq_policy *policy, unsigned int normal)
{
	unsigned long until;
	unsigned int cpu;

	if (policy->cpu < BIG_FIRST_CPU || policy->cpu >= BIG_FIRST_CPU + 2)
		return normal;
	until = READ_ONCE(dxj5_a75_until);
	if (!until || time_after_eq(jiffies, until) || !READ_ONCE(smart_enable))
		return normal;
	for_each_cpu(cpu, policy->cpus) {
		struct rq *rq = cpu_rq(cpu);

		if (idle_cpu(cpu) || !READ_ONCE(rq->nr_running))
			continue;
		if (uclamp_rq_util(rq, SCHED_CAPACITY_SCALE) < SCHED_CAPACITY_SCALE)
			continue;
		/* cpufreq and thermal/QoS remain authoritative, including hot bins. */
		return min_t(unsigned int, READ_ONCE(policy->max), policy->cpuinfo.max_freq);
	}
	return normal;
}
