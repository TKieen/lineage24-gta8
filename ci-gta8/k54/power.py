# SPDX-License-Identifier: GPL-2.0
"""SM-X205 4-003b power path, native SC27xx PHY and fuel gauge."""
from pathlib import Path
import re
import shutil
from board import OLD, between, replace_once


def power():
    usb = Path('drivers/usb/musb/musb_sprd.c')
    t = usb.read_text()
    t = t.replace('extern bool oplus_get_bc12_done_sprd(void);','')
    t = t.replace('extern int oplus_get_charger_type_sprd(void);','')
    t = replace_once(t, 'extern void tp_charge_status_switch(int status);',
        '''static int dxj5_vbus;
int sprd_touch_get_usb_status(void);
int sprd_touch_get_usb_status(void)
{
    return READ_ONCE(dxj5_vbus);
}''')
    for i in (0,1):
        t = replace_once(t, f'tp_charge_status_switch({i});',f'WRITE_ONCE(dxj5_vbus, {i});')
    start = t.index('static bool musb_sprd_is_connect_host(struct sprd_glue *glue)\n{')
    end = t.index('static void musb_sprd_charger_mode', start)
    t = t[:start]+'''static bool musb_sprd_is_connect_host(struct sprd_glue *glue)
{
    struct usb_phy *phy = glue->xceiv;
    enum usb_charger_type type;

    if (!phy || !phy->charger_detect)
        return false;
    type = phy->charger_detect(phy);
    return type == SDP_TYPE || type == CDP_TYPE;
}

'''+t[end:]
    usb.write_text(t)
    hx = Path('drivers/input/touchscreen/hxchipset/himax_ic_incell_core.c')
    # The Samsung panel global was only a notification to the 4.14 DDI.
    t = hx.read_text().replace('extern int tp_gesture;', '')
    hx.write_text(re.sub(r'^\s*tp_gesture = [01];$', '', t, flags=re.M))
    ps = Path('drivers/power/supply')
    mk = ps/'Makefile'
    t = replace_once(mk.read_text(), 'sc27xx_fuel_gauge_core.o unisoc_battery.o sprd_battery_info.o',
                     'sc27xx_fuel_gauge_core.o sprd_battery_info.o')
    mk.write_text(t+'\nobj-y += battery_id_via_adc.o sgm4154x_charger.o\n')
    adc = ps/'battery_id_via_adc.c'
    shutil.copyfile(OLD/adc.with_suffix('.h'),adc.with_suffix('.h'))
    # K4 on this tablet uses the three-entry 1H10 battery ID table.
    t = (OLD/adc).read_text().replace('devm_iio_channel_get(&g_md_adc_pdev->dev,','iio_channel_get(&g_md_adc_pdev->dev,')
    t = t.replace('channel = iio_channel_get(&g_md_adc_pdev->dev, "customer_bat_id"); // iio_channel_get',
                   'channel = iio_channel_get(&g_md_adc_pdev->dev, "customer_bat_id");')
    t = t.replace('ret = iio_read_channel_processed(channel, &val);\n\tif (ret < 0) {',
                  'ret = iio_read_channel_processed(channel, &val);\n\tif (ret < 0) {\n\t\tiio_channel_release(channel);')
    t = replace_once(t, 'id_voltage = battery_get_bat_id_voltage();',
            'if (!g_md_adc_pdev)\n\t\t\treturn -EPROBE_DEFER;\n\t\tid_voltage = battery_get_bat_id_voltage();')
    adc.write_text(t)
    p = ps/'sc27xx_fuel_gauge_core.c'
    t = p.read_text().replace('#include "unisoc_battery.h"', '')
    t = re.sub(r'^\s*(battery_init\(pdev\);|dev_err\(dev, "oplus_chg battery_init done\\n"\);)$','',t,flags=re.M)
    p.write_text(t)
    p = ps/'sprd_battery_info.c'
    t = p.read_text().replace('#include "unisoc_battery.h"', '#include "battery_id_via_adc.h"')
    p.write_text(replace_once(t,'battery_id = fgauge_get_profile_id();',
        'battery_id = battery_get_bat_id();\n\tif (battery_id < 0)\n\t\treturn battery_id;'))
    p = ps/'charger-manager.c'
    t = p.read_text()
    a = t.index('\n\t}', t.index('of_property_read_string_index(np, "cm-chargers"'))
    t = t[:a]+'''
        /* Samsung's original board overlay carries a generic placeholder.
         * This lab targets only the SM-X205 with verified SGM4154X at 4-003b. */
        if (num_chgs == 1 && desc->psy_charger_stat[0] &&
            !strcmp(desc->psy_charger_stat[0], "fan54015_charger") &&
            of_property_read_bool(np, "samsung,dxj5-sgm4154x"))
            desc->psy_charger_stat[0] = "sgm4154x_charger";
'''+t[a:]
    p.write_text(t)
    p = ps/'sgm4154x_charger.c'
    t = (OLD/p).read_text().replace('#include "battery_id_via_adc.h"', '#include <linux/power/sprd_battery_info.h>')
    # The 5.4 sc27xx Type-C driver emits EXTCON_USB for sink events.
    t = t.replace('EXTCON_SINK','EXTCON_USB')
    t = replace_once(t,'if (iindpm < SGM4154X_IINDPM_I_MIN) {',
                     'if (iindpm <= SGM4154X_IINDPM_I_MIN) {')
    t = replace_once(t,'else if (iindpm > SGM4154X_IINDPM_I_MIN && iindpm <= 3100)',
                     'else if (iindpm <= 3100)')
    t = replace_once(t,'else if (iindpm > 3100 && iindpm < SGM4154X_IINDPM_I_MAX) {','else {')
    t = t.replace('struct power_supply_charge_current', 'struct sprd_battery_charge_current')
    t = t.replace('struct power_supply_battery_info bat_info;', 'struct sprd_battery_info bat_info = {};')
    t = replace_once(t,between(t,'int bat_id = 0;', 'if (ret) {'),
        'ret = sprd_battery_get_battery_info(info->psy_usb, &bat_info);\n\t')
    t = replace_once(t,between(t,'dev_warn(info->dev, "no battery information is supplied', '} else {'),
                     'return ret;\n\t')
    t = t.replace('power_supply_put_battery_info(', 'sprd_battery_put_battery_info(')
    t = t.replace('CM_FAST_CHARGE_ENABLE_CMD','CM_FAST_CHARGE_OVP_ENABLE_CMD')
    t = t.replace('CM_FAST_CHARGE_DISABLE_CMD','CM_FAST_CHARGE_OVP_DISABLE_CMD')
    t = t.replace('POWER_SUPPLY_PROP_CHARGE_ENABLED','POWER_SUPPLY_PROP_CALIBRATE')
    t = re.sub(r'case FLOAT_TYPE:\s*val->intval = POWER_SUPPLY_USB_TYPE_FLOAT;\s*break;', '', t)
    t = t.replace('\n\tPOWER_SUPPLY_USB_TYPE_FLOAT,','')
    # 5.4 uses STATUS commands for the power path and PRESENT for cable
    # state. Keep the board driver's own timed watchdog and charge limits.
    t = replace_once(t,'case POWER_SUPPLY_PROP_STATUS:\n\t\tif (info->limit)',
        '''case POWER_SUPPLY_PROP_STATUS:
        if (val->intval == CM_POWER_PATH_ENABLE_CMD) {
            ret = sgm4154x_get_hiz_mode(info, &enabled);
            if (!ret)
                val->intval = !enabled;
            break;
        }
		if (info->limit)''')
    t = replace_once(t,'ret = sgm4154x_charger_set_status(info, val->intval);',
        '''if (val->intval == CM_POWER_PATH_ENABLE_CMD)
            ret = sgm4154x_exit_hiz_mode(info);
        else if (val->intval == CM_POWER_PATH_DISABLE_CMD)
            ret = sgm4154x_enter_hiz_mode(info);
        else
            ret = sgm4154x_charger_set_status(info, val->intval);''')
    t = replace_once(t,between(t,'case POWER_SUPPLY_PROP_FEED_WATCHDOG:', 'case POWER_SUPPLY_PROP_CONSTANT_CHARGE_VOLTAGE_MAX:'),
        '''case POWER_SUPPLY_PROP_PRESENT:
        if (val->intval) {
            ret = sgm4154x_charger_feed_watchdog(info, 0);
            if (!ret)
                mod_delayed_work(system_wq, &info->wdt_work, HZ * 15);
        } else if (!info->otg_enable) {
            cancel_delayed_work_sync(&info->wdt_work);
        }
        break;
    ''')
    for key in ('POWER_PATH_ENABLED','DUMP_CHARGER_IC','CHARGE_DONE','EN_CHG_TIMER'):
        name='POWER_SUPPLY_PROP_'+key
        t = re.sub(r'\tcase '+name+r':\n(?:(?!\tcase |\tdefault:).)*?\t\tbreak;', '', t, flags=re.S)
        t = t.replace('\tcase '+name+':','').replace('\t'+name+',','')
    t = t.replace('\tPOWER_SUPPLY_PROP_CALIBRATE,','\tPOWER_SUPPLY_PROP_CALIBRATE,\n\tPOWER_SUPPLY_PROP_PRESENT,')
    p.write_text(t)
