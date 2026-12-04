/*
 * SPDX-FileCopyrightText: The LineageOS Project
 * SPDX-License-Identifier: Apache-2.0
 */

package com.xiaomi.settings.display

import android.content.Context
import android.content.Intent
import com.xiaomi.settings.PartsPrefs
import com.xiaomi.settings.utils.SysfsUtils

object AodBrightnessController {
    private const val KEY_AOD_BRIGHTNESS = "aod_brightness_mode"

    const val ACTION_AOD_CONFIG_CHANGED = "com.xiaomi.settings.display.AOD_CONFIG_CHANGED"

    const val DOZE_BRIGHTNESS_NODE = "/sys/class/mi_display/disp-DSI-0/doze_brightness"
    const val DOZE_BRIGHTNESS_HBM = 1
    const val DOZE_BRIGHTNESS_LBM = 2

    enum class Mode(val prefValue: String) {
        AUTO("auto"),
        HIGH("high"),
        LOW("low");

        companion object {
            fun fromPrefValue(value: String?): Mode =
                entries.find { it.prefValue == value } ?: AUTO
        }
    }

    fun isSupported(): Boolean = SysfsUtils.exists(DOZE_BRIGHTNESS_NODE)

    fun writeDozeBrightness(value: Int): Boolean =
        SysfsUtils.writeInt(DOZE_BRIGHTNESS_NODE, value)

    fun getMode(context: Context): Mode =
        Mode.fromPrefValue(PartsPrefs.main(context).getString(KEY_AOD_BRIGHTNESS, null))

    fun setMode(context: Context, mode: Mode) {
        PartsPrefs.main(context).edit().putString(KEY_AOD_BRIGHTNESS, mode.prefValue).apply()
        AodService.startService(context)
        context.sendBroadcast(Intent(ACTION_AOD_CONFIG_CHANGED).setPackage(context.packageName))
    }
}
