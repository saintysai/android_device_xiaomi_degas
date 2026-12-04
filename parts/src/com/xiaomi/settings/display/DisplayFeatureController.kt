/*
 * SPDX-FileCopyrightText: The LineageOS Project
 * SPDX-License-Identifier: Apache-2.0
 */

package com.xiaomi.settings.display

import android.content.Context
import android.content.Intent
import android.util.Log
import com.xiaomi.settings.PartsPrefs

object DisplayFeatureController {
    private const val TAG = "DisplayFeatureController"
    private val DEBUG = Log.isLoggable(TAG, Log.DEBUG)

    private const val KEY_TRUE_TONE = "true_tone_enabled"

    const val ACTION_TRUE_TONE_CHANGED = "com.xiaomi.settings.display.TRUE_TONE_CHANGED"

    fun isTrueToneEnabled(context: Context): Boolean =
        PartsPrefs.main(context).getBoolean(KEY_TRUE_TONE, false)

    fun setTrueToneEnabled(context: Context, enabled: Boolean) {
        PartsPrefs.main(context).edit().putBoolean(KEY_TRUE_TONE, enabled).apply()
        ColorService.startService(context)
        context.sendBroadcast(Intent(ACTION_TRUE_TONE_CHANGED).setPackage(context.packageName))
    }

    fun applyTrueTone(context: Context): Boolean {
        val enabled = isTrueToneEnabled(context)
        if (DEBUG) Log.d(TAG, "applyTrueTone enabled=$enabled")
        return DisplayFeatureWrapper.setFeature(
            DisplayFeatureWrapper.MODE_TRUE_TONE,
            if (enabled) DisplayFeatureWrapper.VALUE_ENABLE else DisplayFeatureWrapper.VALUE_DISABLE,
            DisplayFeatureWrapper.COOKIE_DEFAULT,
        )
    }
}
