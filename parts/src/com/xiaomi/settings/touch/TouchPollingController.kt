/*
 * SPDX-FileCopyrightText: The LineageOS Project
 * SPDX-License-Identifier: Apache-2.0
 */

package com.xiaomi.settings.touch

import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.service.quicksettings.TileService
import android.util.Log
import com.xiaomi.settings.PartsPrefs

object TouchPollingController {
    private const val TAG = "TouchPollingController"
    private val DEBUG = Log.isLoggable(TAG, Log.DEBUG)

    private const val KEY_HIGH_TOUCH_POLLING = "high_touch_polling"

    const val ACTION_POLLING_CHANGED = "com.xiaomi.settings.touch.POLLING_CHANGED"

    @Volatile private var resolvedReportRateMode: Int? = null

    fun isEnabled(context: Context): Boolean =
        PartsPrefs.main(context).getBoolean(KEY_HIGH_TOUCH_POLLING, false)

    fun setEnabled(context: Context, enabled: Boolean) {
        PartsPrefs.main(context).edit().putBoolean(KEY_HIGH_TOUCH_POLLING, enabled).apply()
        TouchGestureService.startService(context)
        context.sendBroadcast(Intent(ACTION_POLLING_CHANGED).setPackage(context.packageName))
        requestTileSync(context)
    }

    fun requestTileSync(context: Context) {
        runCatching {
            TileService.requestListeningState(
                context,
                ComponentName(context, TouchPollingTileService::class.java),
            )
        }
    }

    fun apply(context: Context): Boolean {
        val enabled = isEnabled(context)
        val arg =
            if (enabled) TouchFeatureWrapper.VALUE_ENABLE else TouchFeatureWrapper.VALUE_DISABLE
        if (DEBUG) Log.d(TAG, "apply highTouchPolling=$enabled")

        resolvedReportRateMode?.let { mode ->
            return TouchFeatureWrapper.setModeValue(
                TouchFeatureWrapper.TOUCH_ID_PRIMARY,
                mode,
                arg,
            )
        }

        val results = ArrayList<Pair<Int, Int>>(TouchFeatureWrapper.REPORT_RATE_MODES.size)
        for (mode in TouchFeatureWrapper.REPORT_RATE_MODES) {
            val rc =
                TouchFeatureWrapper.setModeValueStatus(
                    TouchFeatureWrapper.TOUCH_ID_PRIMARY,
                    mode,
                    arg,
                ) ?: return false
            if (rc >= 0) {
                if (mode != TouchFeatureWrapper.MODE_TOUCH_REPORT_RATE) {
                    Log.i(TAG, "Selected fallback touch report-rate mode $mode")
                }
                resolvedReportRateMode = mode
                return true
            }
            results.add(mode to rc)
        }

        val summary = results.joinToString(", ") { (mode, rc) -> "mode $mode (rc=$rc)" }
        Log.w(
            TAG,
            "High touch polling unsupported via $summary; " +
                "FocalTech panels bind report rate to Touch Game Mode",
        )
        return false
    }
}
