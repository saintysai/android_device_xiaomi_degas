/*
 * SPDX-FileCopyrightText: The LineageOS Project
 * SPDX-License-Identifier: Apache-2.0
 */

package com.xiaomi.settings.display

import android.content.Context
import android.content.Intent
import com.xiaomi.settings.PartsPrefs

object AodBrightnessController {
    private const val KEY_AOD_BRIGHTNESS = "aod_brightness_mode"

    const val ACTION_AOD_CONFIG_CHANGED = "com.xiaomi.settings.display.AOD_CONFIG_CHANGED"

    enum class Mode(val prefValue: String) {
        AUTO("auto"),
        HIGH("high"),
        LOW("low");

        companion object {
            fun fromPrefValue(value: String?): Mode =
                entries.find { it.prefValue == value } ?: AUTO
        }
    }

    fun getMode(context: Context): Mode =
        Mode.fromPrefValue(PartsPrefs.main(context).getString(KEY_AOD_BRIGHTNESS, null))

    fun setMode(context: Context, mode: Mode) {
        PartsPrefs.main(context).edit().putString(KEY_AOD_BRIGHTNESS, mode.prefValue).apply()
        AodService.startService(context)
        context.sendBroadcast(Intent(ACTION_AOD_CONFIG_CHANGED).setPackage(context.packageName))
    }
}
