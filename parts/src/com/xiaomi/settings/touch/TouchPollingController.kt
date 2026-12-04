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
        runCatching {
            TileService.requestListeningState(
                context,
                ComponentName(context, TouchPollingTileService::class.java),
            )
        }
    }

    fun apply(context: Context): Boolean {
        val enabled = isEnabled(context)
        val arg = if (enabled) 1 else 0
        if (DEBUG) Log.d(TAG, "apply highTouchPolling=$enabled")

        resolvedReportRateMode?.let { mode ->
            return TouchFeatureWrapper.setModeValue(
                TouchFeatureWrapper.TOUCH_ID_PRIMARY,
                mode,
                arg,
            )
        }

        val rc9 =
            TouchFeatureWrapper.setModeValueStatus(
                TouchFeatureWrapper.TOUCH_ID_PRIMARY,
                TouchFeatureWrapper.MODE_TOUCH_REPORT_RATE,
                arg,
            )
        if (rc9 != null && rc9 >= 0) {
            resolvedReportRateMode = TouchFeatureWrapper.MODE_TOUCH_REPORT_RATE
            return true
        }
        if (rc9 == null) {
            return false
        }

        val rc202 =
            TouchFeatureWrapper.setModeValueStatus(
                TouchFeatureWrapper.TOUCH_ID_PRIMARY,
                TouchFeatureWrapper.MODE_TOUCH_GOODIX_REPORT_RATE,
                arg,
            )
        if (rc202 != null && rc202 >= 0) {
            Log.i(TAG, "Mode 9 rejected (rc=$rc9); switched to Goodix report-rate mode 202")
            resolvedReportRateMode = TouchFeatureWrapper.MODE_TOUCH_GOODIX_REPORT_RATE
            return true
        }

        Log.w(
            TAG,
            "High touch polling unsupported via mode 9 (rc=$rc9) and Goodix mode 202 (rc=$rc202); " +
                "FocalTech panels bind report rate to Touch Game Mode",
        )
        return false
    }
}
