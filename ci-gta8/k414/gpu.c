/* SPDX-License-Identifier: GPL-2.0 */
/* UMS512 T618. Only the last three software OPPs share the variable GPLL. */
static int dxj5_gpu_select(unsigned int idx)
{
	struct gpu_reg_info *cfg = &gpu_dvfs_ctx.dvfs_index_cfg;

	return regmap_update_bits(cfg->regmap_ptr, cfg->args[0], cfg->args[1], idx);
}

int kbase_platform_set_freq_volt(int freq, int volt)
{
	struct clk *src;
	unsigned long rate, actual;
	bool on;
	int ret = 0, index;
	static bool high_seen;

	if (freq <= 0 || freq > 950000000 || freq % FREQ_KHZ)
		return -EINVAL;
	index = freq_search(gpu_dvfs_ctx.freq_list,
			    gpu_dvfs_ctx.freq_list_len, freq / FREQ_KHZ);
	if (index < 0 || index >= gpu_dvfs_ctx.freq_list_len)
		return -EINVAL;
	down(gpu_dvfs_ctx.sem);
	on = gpu_dvfs_ctx.gpu_power_on && gpu_dvfs_ctx.gpu_clock_on;
	if (index >= 4) {
		src = gpu_dvfs_ctx.freq_list[index].clk_src;
		if (IS_ERR_OR_NULL(src) || src != gpu_dvfs_ctx.freq_list[4].clk_src ||
		    strcmp(__clk_get_name(src), "gpll")) {
			ret = -EINVAL;
			goto out;
		}
		rate = (unsigned long)freq;
		actual = clk_get_rate(src);
		if (actual < rate - 1000000 || actual > rate + 1000000) {
			/* First switch to the 768 MHz fixed source before retuning. */
			if (on && gpu_dvfs_ctx.freq_cur->clk_src == src) {
				ret = dxj5_gpu_select(3);
				if (ret)
					goto out;
				udelay(200);
			}
			ret = clk_set_rate(src, rate);
			actual = clk_get_rate(src);
			if (ret || actual < rate - 1000000 || actual > rate + 1000000) {
				ret = ret ? ret : -ERANGE;
				pr_warn_ratelimited("dxj5: GPLL request=%lu readback=%lu err=%d\n",
						    rate, actual, ret);
				index = 3;
			}
		}
	}
	/* The hardware mux has a single GPLL source at index 4. */
	if (on) {
		int err = dxj5_gpu_select(min(index, 4));

		if (err) {
			ret = err;
			goto out;
		}
		if (!ret && index == 6 && !high_seen) {
			high_seen = true;
			pr_info("dxj5: GPU mux=4 GPLL=%lu Hz (clock framework)\n",
				clk_get_rate(gpu_dvfs_ctx.freq_list[index].clk_src));
		}
	}
	gpu_dvfs_ctx.cur_index = index;
	gpu_dvfs_ctx.freq_cur = &gpu_dvfs_ctx.freq_list[index];
	trace_clock_set_rate(VENDOR_FTRACE_MODULE_NAME, gpu_dvfs_ctx.freq_cur->freq,
			     raw_smp_processor_id());
out:
	up(gpu_dvfs_ctx.sem);
	return ret;
}
