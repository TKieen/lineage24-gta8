# SPDX-License-Identifier: GPL-2.0
"""Adapt the Tab A8 hardware paths without loading any 4.14 binaries."""
from pathlib import Path
import shutil
import re
from board import OLD, HERE, between, replace_once


def peripherals():
    # Bring the stale prototype and two misspelled field names in line with
    # the vendor definition. Do not alter current, temperature or voltage limits.
    chg = Path('drivers/power/supply/bq25890_charger.c')
    text = replace_once(chg.read_text(),
        'bq25890_charger_set_limit_current(struct bq25890_charger_info *info, u32 limit_cur);',
        'bq25890_charger_set_limit_current(struct bq25890_charger_info *info, u32 limit_cur, bool enable);')
    text, count = re.subn(r'info->actual_limit_cur\b', 'info->actual_limit_current',text)
    assert count == 2
    chg.write_text(text)
    reg = Path('drivers/regulator/sc2730-regulator.c')
    text, donor = reg.read_text(), (OLD/reg).read_text()
    defs = [l for l in donor.splitlines() if l.startswith('#define SC2730_LDO_VDDVIB_')]
    assert len(defs)==4
    text = replace_once(text,'\tSC2730_LDO_VDDKPLED,','\tSC2730_LDO_VDDKPLED,\n\tSC2730_LDO_VDDVIB,')
    a = text.index('enum sc2730_regulator_id {')
    text = text[:a]+'\n'.join(defs)+'\n\n'+text[a:]
    a = donor.index('\tSC2730_REGU_LINEAR(LDO_VDDVIB,')
    b = text.index('\n};',text.index('SC2730_REGU_LINEAR(LDO_VDDKPLED,'))
    reg.write_text(text[:b]+'\n'+donor[a:donor.index('),',a)+2]+text[b:])
    codec = Path('sound/soc/codecs')
    shutil.copytree(OLD/codec/'aw882xx',codec/'aw882xx')
    with (codec/'Makefile').open('a') as f:
        f.write('\nsnd-soc-aw882xx-objs := aw882xx/aw882xx.o aw882xx/aw_monitor.o '
                'aw882xx/aw_bin_parse.o aw882xx/aw_device.o aw882xx/aw_init.o '
                'aw882xx/aw_calib.o aw882xx/aw_dsp.o aw882xx/aw_spin.o\n'
                'obj-y += snd-soc-aw882xx.o\n')


def migrate_cpu():
    cpu = Path('drivers/cpufreq')
    for item in ('cpufreqhw.c','cpufreqhw.h','cpufreq-common.c','cpufreq-common.h',
                 'hwdvfs-normal.c','hwdvfs-normal.h','hwdvfs-archdata.c','hwdvfs-archdata.h',
                 'sysfs-normal.c'):
        target = cpu/('sprd-'+item)
        shutil.copyfile(OLD/target, target)
    path = cpu/'Kconfig.arm'
    path.write_text(replace_once(path.read_text(), 'config ARM_SPRD_CPUFREQ_V2\n',
        'config ARM_SPRD_GTA8_CPUFREQ\n\tbool "Samsung UMS512 25C10 hardware DVFS"\n'
        '\tdepends on ARCH_SPRD && CPU_FREQ\n\tselect PM_OPP\n\nconfig ARM_SPRD_CPUFREQ_V2\n'))
    with (cpu/'Makefile').open('a') as mf:
        mf.write('\nobj-$(CONFIG_ARM_SPRD_GTA8_CPUFREQ) += sprd-cpufreqhw.o sprd-cpufreq-common.o '
                 'sprd-hwdvfs-normal.o sprd-sysfs-normal.o sprd-hwdvfs-archdata.o\n')
    path = cpu/'sprd-cpufreqhw.c'
    t = replace_once(path.read_text(), 'ret = cpufreq_table_validate_and_show(policy, freq_table);',
                     'policy->freq_table = freq_table;\n\tret = cpufreq_table_validate_and_sort(policy);')
    t = replace_once(t, 'sprd_hardware_cpufreq_table_verify(struct cpufreq_policy *policy)',
                        'sprd_hardware_cpufreq_table_verify(struct cpufreq_policy_data *policy)')
    t = replace_once(t, '| CPUFREQ_HAVE_GOVERNOR_PER_POLICY,',
                     '| CPUFREQ_HAVE_GOVERNOR_PER_POLICY | CPUFREQ_IS_COOLING_DEV,')
    t = replace_once(t, 'policy->dvfs_possible_from_any_cpu = true;',
                     'dev_pm_opp_of_register_em(policy->cpus);\n\tpolicy->dvfs_possible_from_any_cpu = true;')
    t = replace_once(t, 'freq = policy->freq_table[idx].frequency;',
                     'freq = policy->freq_table[idx].frequency;\n'
                     '\tif (freq > 2002000UL && IS_ERR_OR_NULL(policy->cdev))\n\t\treturn -EAGAIN;')
    path.write_text(t)
    path = cpu/'sprd-hwdvfs-normal.c'
    t = path.read_text()
    t = replace_once(t, between(t,'blk_sd_map = syscon_regmap_lookup_by_name(dcdc_node,',
                                   'if (of_find_property(dcdc_node, "dcdc-idle-voltage"'), '''
        /* These 25C10 CPU supplies have a single syscon with two cells. */
        blk_sd_map = syscon_regmap_lookup_by_phandle_args(dcdc_node, "syscons",
                                                         2, syscon_args);
        if (IS_ERR(blk_sd_map)) {
                ret = PTR_ERR(blk_sd_map);
                goto err_pwr_free;
        }
        pdev->pwr[ix].blk_sd_map = blk_sd_map;
        pdev->pwr[ix].blk_reg = syscon_args[0];
        pdev->pwr[ix].blk_off = syscon_args[1];

        ''')
    for op in ['lock','unlock']:
        t = t.replace(f'i2c_{op}_adapter(client->adapter);',
                      f'i2c_{op}_bus(client->adapter, I2C_LOCK_ROOT_ADAPTER);')
    path.write_text(t)
    path = cpu/'sprd-sysfs-normal.c'
    # 5.4 keeps cpufreq_global_kobject private. The cpudvfs directory
    # now belongs to the CPU subsystem. Its parent is a borrowed reference.
    t = path.read_text().replace('kobject_put(cpufreq_global_kobject);','')
    t = t.replace('#include <linux/kernel.h>','#include <linux/kernel.h>\n#include <linux/cpu.h>')
    path.write_text(t.replace('cpufreq_global_kobject','&cpu_subsys.dev_root->kobj'))
    # The vendor callback only connects when the v2 module loads. This driver
    # is built in, so bind the real implementation at link time instead.
    path = Path('drivers/thermal/cpu_cooling.c')
    t = path.read_text()
    t = replace_once(t, 'static unsigned int  (*cpufreq_update_opp_ptr)(int cpu, int temp);',
                     'extern unsigned int sprd_cpufreq_update_opp(int cpu, int temp);\n'
                     'static unsigned int (*const cpufreq_update_opp_ptr)(int, int) = sprd_cpufreq_update_opp;')
    t = t[:t.index('static int __nocfi cpufreq_dvfs_module_notifier')] + t[t.index('MODULE_DESCRIPTION("sprd cpufreq cooling driver")'):]
    path.write_text(t)


def migrate_gpu():
    gpu = Path('kernel_modules/kernel5.4/gpu/gondul/mali')
    path = gpu/'platform/sharkl5Pro/mali_kbase_config_sharkl5Pro.c'
    t = path.read_text()
    t = replace_once(t, 'gpu_dvfs_ctx.dvfs_index_cfg.args[1], gpu_dvfs_ctx.cur_index);',
                     'gpu_dvfs_ctx.dvfs_index_cfg.args[1], min(gpu_dvfs_ctx.cur_index, 4));')
    t = t[:t.index('void kbase_platform_limit_max_freq(struct device *dev)')]
    t = t.replace('!strcmp(auto_efuse,', 'auto_efuse && !strcmp(auto_efuse,')
    t = t.replace('auto_efuse = (char*)of_get_property(hwf, "efuse", NULL);',
        'of_property_read_string(hwf, "efuse", &auto_efuse);\n\t\tof_node_put(hwf);')
    t += '''
void kbase_platform_limit_max_freq(struct device *dev)
{
    struct device_node *node = of_find_node_by_path("/hwfeature/auto");
    const char *chip = NULL;
    int i, first = 5;

    if (node && !of_property_read_string(node, "efuse", &chip)) {
        if (!strcmp(chip, "T618"))
            first = 7;
        else if (!strcmp(chip, "T610"))
            first = 3;
    }
    of_node_put(node);
    for (i = first; i < gpu_dvfs_ctx.freq_list_len; i++)
        dev_pm_opp_disable(dev, gpu_dvfs_ctx.freq_list[i].freq * FREQ_KHZ);
}

'''
    impl = (HERE.parent/'k414/gpu.c').read_text()
    impl = re.sub(r'\ttrace_clock_set_rate\(VENDOR_FTRACE_MODULE_NAME,.*?raw_smp_processor_id\(\)\);','',impl,flags=re.S)
    path.write_text('#include <linux/delay.h>\n'+t+impl)
    # Native 5.4 Mali r34p0 in the main build so that modpost checks symbols.
    with Path('drivers/gpu/Makefile').open('a') as f:
        f.write('\nobj-y += dxj5_mali/\n')
    shutil.copytree(gpu, 'drivers/gpu/dxj5_mali', symlinks=True)
    path = Path('drivers/gpu/dxj5_mali/Kbuild')
    t = path.read_text().replace('CONFIG_MALI_MIDGARD ?= m', 'CONFIG_MALI_MIDGARD := y')
    t = t.replace('CONFIG_MALI_FENCE_DEBUG ?= y','CONFIG_MALI_FENCE_DEBUG := n')
    t = t.replace('CONFIG_MALI_DEBUG ?= y','CONFIG_MALI_DEBUG := n')
    t = t.replace('MALI_KBASE_PLATFORM_PATH=../../$(src)/platform/', 'MALI_KBASE_PLATFORM_PATH=$(src)/platform/')
    t = t.replace('    $(src)/platform/$(MALI_PLATFORM_DIR)/Kbuild','')
    path.write_text(t)
    # The 5.4 vendor tree combines old region-based functions with newer
    # allocation-based r34 headers and job manager. Use the matching r34
    # implementations for these functions from the pinned Tab A8 kernel.
    path = path.parent/'mali_kbase_mem.c'
    mem = path.read_text()
    old = (OLD/'drivers/sprd_modules/mali_gondul/mali_kbase_mem.c').read_text()
    start = 'struct kbase_mem_phy_alloc *kbase_map_external_resource('
    mem = mem[:mem.index('int kbase_map_external_resource(')] + old[old.index(start):]
    mem = replace_once(mem, 'kbase_jd_user_buf_unmap(kctx, alloc, writeable);',
                       'kbase_jd_user_buf_unmap(kctx, alloc, reg, writeable);')
    # An external allocation can outlive its region when the job retires.
    shrink = 'kbase_mem_shrink_cpu_mapping(kctx, reg, 0, alloc->nents);'
    mem = replace_once(mem, shrink, 'if (!kbase_is_region_invalid_or_free(reg) && reg->gpu_alloc == alloc)\n\t\t'+shrink)
    path.write_text(mem)
    r9 = Path('drivers/gpu/drm/sprd/gsp/gsp_r9p0')
    vendor = Path('kernel_modules/kernel5.4/display/gsp/gsp_r9p0')
    # Match the in-tree UAPI without adding a non-existent userspace field.
    path = r9/'gsp_r9p0_core.c'
    path.write_text(replace_once(path.read_text(),'para->hdr_regamma_lut_table[i]','hdr_default_regamma_tbl[i]'))
    hdr = (vendor/'gsp_hdr_param.h').read_text()
    a = hdr.index('uint32_t hdr_default_regamma_tbl[')
    with (r9/'gsp_hdr_param.h').open('a') as h:
        h.write('\nstatic const '+hdr[a:hdr.index('};',a)+2]+'\n')


def migrate_himax():
    hx = Path('drivers/input/touchscreen/hxchipset')
    donor = OLD/hx.parent/'Tab_A8/hxchipset'
    for path in donor.glob('*.[ch]'):
        if path.name != 'himax_sec.c':
            shutil.copyfile(path, hx/path.name)
    shutil.copyfile(donor/'Kconfig',hx/'Kconfig')
    shutil.copytree(donor/'firmware',hx/'firmware',dirs_exist_ok=True)
    path = hx/'himax_debug.c'
    t = path.read_text()
    a = t.index('static int str_idx_of_str(char *base, char *find)\n{')
    b = t.index('\n}',a)+2
    path.write_text(t[:a]+'''static int str_idx_of_str(char *base, char *find)
{
	const char *match = strstr(base, find);

	return match ? (int)(match - base) : -1;
}'''+t[b:])
    path = hx/'himax_ic_incell_core.c'
    text = path.read_text()
    a = text.index('struct firmware *tmp_fw_entry;',text.index('int hx_0f_op_file_dirly(char *file_name)'))
    b = text.index('#endif', a)
    text = text[:a]+'struct firmware fallback = {0};\n\tstruct firmware *tmp_fw_entry = &fallback;\n'+text[b:]
    a = text.index('if (tmp_fw_entry != NULL)',a)
    b = text.index('#endif',a)
    path.write_text(text[:a]+text[b:])
    (hx/'Makefile').write_text('''# SPDX-License-Identifier: GPL-2.0
ccflags-y += -D__HIMAX_HX83102_MOD__ -D__KERNEL_KALLSYMS_ALL_ENABLED__
obj-y += himax_ic_HX83102.o himax_ic_incell_core.o himax_common.o himax_platform.o
obj-$(CONFIG_TOUCHSCREEN_HIMAX_INSPECT) += himax_inspection.o
obj-$(CONFIG_TOUCHSCREEN_HIMAX_DEBUG) += himax_debug.o
''')
    path = hx/'himax_common.h'
    t = path.read_text().replace('#include <linux/input/sec_cmd.h>','').replace('struct sec_cmd_data sec;', '')
    t = t.replace('#define HX_RESUME_BY_DDI', '/* resume from SPI dev_pm_ops */')
    path.write_text(t)
    path = hx/'himax_common.c'
    t = path.read_text().replace('#include <linux/sprd_drm_notifier.h>','')
    for first, end in [('static int himax_drm_notifier_callback','static ssize_t himax_ts_factory_check_show'),
                       ('extern struct sec_cmd himax_commands[];', '/*Tab A8 code for AX6300DEV-1218 by hehaoran at 20211003 end*/'),
                       ('ts->drm_notify.notifier_call = himax_drm_notifier_callback;', '#if defined(KERNEL_VER_ABOVE_4_19)'),
                       ('ret = hx_sec_fn_init(ts);','tp_is_used = HXCHIPSET;'),
                       ('err_hx_sec_fn_init_failed:', 'hx_init_sec_failed(ts);')]:
        t = t.replace(between(t, first, end),'')
    for stmt in ['disp_notifier_unregister(&ts->drm_notify);','tp_is_used = HXCHIPSET;', 'hx_init_sec_failed(ts);']:
        t = t.replace(stmt,'')
    t = re.sub(r'^.*\bBTN_PALM\b.*$', '', t,flags=re.M)
    path.write_text(t)
    path = hx/'himax_platform.h'
    path.write_text(path.read_text().replace('extern enum tp_module_used tp_is_used;', '')
                    .replace('#include <linux/touchscreen_info.h>', ''))
    path = hx/'himax_platform.c'
    t = path.read_text()
    t = t.replace(between(t, 'if (tp_is_used != UNKNOWN_TP)', 'if (g_mmi_refcnt++'), '')
    t = replace_once(t, '.of_match_table = himax_match_table,', '.of_match_table = himax_match_table,\n\t\t.pm = &himax_common_pm_ops,')
    path.write_text(t)
