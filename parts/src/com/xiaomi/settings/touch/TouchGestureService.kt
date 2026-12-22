/*
 * SPDX-FileCopyrightText: The LineageOS Project
 * SPDX-License-Identifier: Apache-2.0
 */

package com.xiaomi.settings.touch

import android.content.ComponentName
import android.content.Intent
import android.os.UserHandle
import android.provider.Settings
import android.service.quicksettings.TileService
import android.util.Log
import android.view.Display
import com.xiaomi.settings.DisplayStateService

class TouchGestureService : DisplayStateService("TouchGestureService") {
    private var lastWasOn = true

    override fun onCreate() {
        super.onCreate()
        listenFor(
            TouchPollingController.ACTION_POLLING_CHANGED,
            TouchTuningController.ACTION_TUNING_CHANGED,
            TouchTuningController.ACTION_RESET_DEFAULTS,
            Intent.ACTION_USER_SWITCHED,
        )
        observe(
            Settings.Secure.getUriFor(Settings.Secure.DOUBLE_TAP_TO_WAKE),
            Settings.Secure.getUriFor(SETTING_DOZE_DOUBLE_TAP_GESTURE),
            Settings.Secure.getUriFor(SETTING_DOZE_TAP_GESTURE),
        )
        watchDisplayState()

        workerHandler.post {
            lastWasOn = displayState == Display.STATE_ON
            TouchTuningController.loadRanges()
            applyTapSettings()
            applyPollingAndTuning()
            runCatching {
                TileService.requestListeningState(
                    this,
                    ComponentName(this, TouchPollingTileService::class.java),
                )
            }
        }
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        workerHandler.post { applyTapSettings() }
        return super.onStartCommand(intent, flags, startId)
    }

    override fun onDisplayStateChanged() {
        val isOn = displayState == Display.STATE_ON
        if (isOn == lastWasOn) return
        lastWasOn = isOn
        applyTapSettings()
        if (isOn) applyPollingAndTuning()
    }

    override fun onSettingChanged() = applyTapSettings()

    override fun onAction(action: String) {
        when (action) {
            TouchPollingController.ACTION_POLLING_CHANGED -> TouchPollingController.apply(this)
            TouchTuningController.ACTION_TUNING_CHANGED -> TouchTuningController.apply(this)
            TouchTuningController.ACTION_RESET_DEFAULTS ->
                TouchTuningController.applyResetDefaults(this)
            Intent.ACTION_USER_SWITCHED -> applyTapSettings()
        }
    }

    private fun applyPollingAndTuning() {
        if (TouchPollingController.isEnabled(this)) TouchPollingController.apply(this)
        if (TouchTuningController.isGameModeEnabled(this)) TouchTuningController.apply(this)
    }

    private fun applyTapSettings() {
        val doubleTap =
            isSettingOn(Settings.Secure.DOUBLE_TAP_TO_WAKE, default = false) ||
                isSettingOn(SETTING_DOZE_DOUBLE_TAP_GESTURE, default = false)
        val singleTap = isSettingOn(SETTING_DOZE_TAP_GESTURE, default = true)
        if (DEBUG) Log.d(TAG, "double tap=$doubleTap, single tap=$singleTap")
        TouchFeatureWrapper.setModeValue(
            TouchFeatureWrapper.MODE_TOUCH_DOUBLETAP,
            if (doubleTap) 1 else 0,
        )
        TouchFeatureWrapper.setModeValue(
            TouchFeatureWrapper.MODE_TOUCH_AOD,
            if (singleTap) 1 else 0,
        )
    }

    private fun isSettingOn(name: String, default: Boolean): Boolean =
        Settings.Secure.getIntForUser(
            contentResolver,
            name,
            if (default) 1 else 0,
            UserHandle.USER_CURRENT,
        ) != 0

    private companion object {
        const val TAG = "TouchGestureService"
        val DEBUG = Log.isLoggable(TAG, Log.DEBUG)
        const val SETTING_DOZE_DOUBLE_TAP_GESTURE = "doze_pulse_on_double_tap"
        const val SETTING_DOZE_TAP_GESTURE = "doze_tap_gesture"
    }
}
