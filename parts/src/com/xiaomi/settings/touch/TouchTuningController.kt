/*
 * SPDX-FileCopyrightText: The LineageOS Project
 * SPDX-License-Identifier: Apache-2.0
 */

package com.xiaomi.settings.touch

import android.content.Context
import android.content.Intent
import android.util.Log
import androidx.annotation.WorkerThread
import com.xiaomi.settings.PartsPrefs
import com.xiaomi.settings.startWorker
import java.util.concurrent.ConcurrentHashMap

object TouchTuningController {
    private const val TAG = "TouchTuningController"
    private val DEBUG = Log.isLoggable(TAG, Log.DEBUG)

    private const val KEY_GAME_MODE = "touch_game_mode_enabled"

    const val ACTION_TUNING_CHANGED = "com.xiaomi.settings.touch.TUNING_CHANGED"
    const val ACTION_RESET_DEFAULTS = "com.xiaomi.settings.touch.RESET_DEFAULTS"

    data class ModeRange(val min: Int, val max: Int, val def: Int)

    enum class Tuning(val key: String, val mode: Int, val factory: ModeRange) {
        UP_THRESHOLD(
            "touch_up_threshold",
            TouchFeatureWrapper.MODE_TOUCH_UP_THRESHOLD,
            ModeRange(0, 4, 3),
        ),
        TOLERANCE("touch_tolerance", TouchFeatureWrapper.MODE_TOUCH_TOLERANCE, ModeRange(0, 4, 2)),
        EDGE_FILTER(
            "touch_edge_filter",
            TouchFeatureWrapper.MODE_TOUCH_EDGE_FILTER,
            ModeRange(0, 3, 2),
        ),
    }

    private val ranges = ConcurrentHashMap<Tuning, ModeRange>()

    fun getRange(tuning: Tuning): ModeRange = ranges[tuning] ?: tuning.factory

    fun hasLoadedRanges(): Boolean = ranges.size == Tuning.entries.size

    @WorkerThread
    fun loadRanges() {
        for (tuning in Tuning.entries) {
            if (ranges.containsKey(tuning)) continue
            val min = TouchFeatureWrapper.getModeMinValue(tuning.mode) ?: continue
            val max = TouchFeatureWrapper.getModeMaxValue(tuning.mode) ?: continue
            if (max <= min) continue
            val def = TouchFeatureWrapper.getModeDefaultValue(tuning.mode) ?: tuning.factory.def
            ranges[tuning] = ModeRange(min, max, def.coerceIn(min, max))
        }
    }

    fun isGameModeEnabled(context: Context): Boolean =
        PartsPrefs.main(context).getBoolean(KEY_GAME_MODE, false)

    fun setGameModeEnabled(context: Context, enabled: Boolean) {
        PartsPrefs.main(context).edit().putBoolean(KEY_GAME_MODE, enabled).apply()
        notifyService(context, ACTION_TUNING_CHANGED)
    }

    fun getValue(context: Context, tuning: Tuning): Int {
        val range = getRange(tuning)
        val prefs = PartsPrefs.main(context)
        return if (prefs.contains(tuning.key)) {
            prefs.getInt(tuning.key, range.def).coerceIn(range.min, range.max)
        } else {
            range.def
        }
    }

    fun setValue(context: Context, tuning: Tuning, value: Int) {
        val range = getRange(tuning)
        PartsPrefs.main(context)
            .edit()
            .putInt(tuning.key, value.coerceIn(range.min, range.max))
            .apply()
        notifyService(context, ACTION_TUNING_CHANGED)
    }

    fun requestResetDefaults(context: Context) {
        val editor = PartsPrefs.main(context).edit()
        Tuning.entries.forEach { editor.remove(it.key) }
        editor.apply()
        notifyService(context, ACTION_RESET_DEFAULTS)
    }

    @WorkerThread
    fun apply(context: Context) {
        val enabled = isGameModeEnabled(context)
        if (DEBUG) Log.d(TAG, "apply gameMode=$enabled")
        TouchFeatureWrapper.setModeValue(
            TouchFeatureWrapper.MODE_TOUCH_GAME_MODE,
            if (enabled) 1 else 0,
        )
        if (!enabled) return
        loadRanges()
        for (tuning in Tuning.entries) {
            TouchFeatureWrapper.setModeValue(tuning.mode, getValue(context, tuning))
        }
    }

    @WorkerThread
    fun applyResetDefaults(context: Context) {
        if (DEBUG) Log.d(TAG, "applyResetDefaults")
        Tuning.entries.forEach { TouchFeatureWrapper.modeReset(it.mode) }
        apply(context)
    }

    private fun notifyService(context: Context, action: String) {
        context.startWorker<TouchGestureService>()
        context.sendBroadcast(Intent(action).setPackage(context.packageName))
    }
}
