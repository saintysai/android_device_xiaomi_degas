/*
 * SPDX-FileCopyrightText: The LineageOS Project
 * SPDX-License-Identifier: Apache-2.0
 */

package com.xiaomi.settings

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.hardware.display.DisplayManager
import android.util.Log
import android.view.Display
import android.view.Display.HdrCapabilities
import com.xiaomi.settings.display.AodService
import com.xiaomi.settings.display.ColorService
import com.xiaomi.settings.telephony.ImsHealService
import com.xiaomi.settings.thermal.ThermalService
import com.xiaomi.settings.touch.TouchGestureService

class BootCompletedReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        if (DEBUG) Log.d(TAG, "Received boot completed intent: ${intent.action}")
        when (intent.action) {
            Intent.ACTION_BOOT_COMPLETED -> onBootCompleted(context)
            Intent.ACTION_LOCKED_BOOT_COMPLETED -> onLockedBootCompleted(context)
        }
    }

    private fun onBootCompleted(context: Context) {
        context.startWorker<ImsHealService>()
        context.startWorker<TouchGestureService>()
        context.startWorker<AodService>()
        context.startWorker<ThermalService>(ThermalService.ACTION_BOOT_COMPLETED_REASSERT)
    }

    private fun onLockedBootCompleted(context: Context) {
        context.startWorker<ColorService>()
        context.startWorker<AodService>()
        context.startWorker<ThermalService>()
        context.startWorker<TouchGestureService>()

        runCatching {
            context.getSystemService(DisplayManager::class.java)?.overrideHdrTypes(
                Display.DEFAULT_DISPLAY,
                intArrayOf(
                    HdrCapabilities.HDR_TYPE_DOLBY_VISION,
                    HdrCapabilities.HDR_TYPE_HDR10,
                    HdrCapabilities.HDR_TYPE_HLG,
                    HdrCapabilities.HDR_TYPE_HDR10_PLUS,
                ),
            )
        }.onFailure { e -> Log.w(TAG, "overrideHdrTypes failed", e) }
    }

    companion object {
        private const val TAG = "BootReceiver"
        private val DEBUG = Log.isLoggable(TAG, Log.DEBUG)
    }
}
