/*
 * SPDX-FileCopyrightText: The LineageOS Project
 * SPDX-License-Identifier: Apache-2.0
 */

package com.xiaomi.settings.touch

import android.content.Context
import android.content.Intent
import android.os.Looper
import android.util.Log
import com.xiaomi.settings.PartsPrefs
import java.util.concurrent.ConcurrentHashMap

object TouchTuningController {
    private const val TAG = "TouchTuningController"
    private val DEBUG = Log.isLoggable(TAG, Log.DEBUG)

    private const val KEY_GAME_MODE = "touch_game_mode_enabled"
    private const val KEY_UP_THRESHOLD = "touch_up_threshold"
    private const val KEY_TOLERANCE = "touch_tolerance"
    private const val KEY_EDGE_FILTER = "touch_edge_filter"

    const val ACTION_TUNING_CHANGED = "com.xiaomi.settings.touch.TUNING_CHANGED"
    const val ACTION_RESET_DEFAULTS = "com.xiaomi.settings.touch.RESET_DEFAULTS"

    data class ModeRange(val min: Int, val max: Int, val def: Int)

    private val TUNING_MODES =
        intArrayOf(
            TouchFeatureWrapper.MODE_TOUCH_UP_THRESHOLD,
            TouchFeatureWrapper.MODE_TOUCH_TOLERANCE,
            TouchFeatureWrapper.MODE_TOUCH_EDGE_FILTER,
        )

    // Verified factory defaults from degas dtbo xiaomi_touch@0 node.
    private val FALLBACK_RANGES =
        mapOf(
            TouchFeatureWrapper.MODE_TOUCH_UP_THRESHOLD to ModeRange(0, 4, 3),
            TouchFeatureWrapper.MODE_TOUCH_TOLERANCE to ModeRange(0, 4, 2),
            TouchFeatureWrapper.MODE_TOUCH_EDGE_FILTER to ModeRange(0, 3, 2),
        )

    private val cachedRanges = ConcurrentHashMap<Int, ModeRange>()

    fun hasCachedRanges(): Boolean = TUNING_MODES.all { cachedRanges.containsKey(it) }

    fun warmModeRanges() {
        if (Looper.myLooper() == Looper.getMainLooper()) {
            Log.w(TAG, "warmModeRanges() skipped on main thread")
            return
        }
        for (mode in TUNING_MODES) {
            getModeRange(mode, allowBinder = true)
        }
    }

    fun getModeRange(mode: Int, allowBinder: Boolean = true): ModeRange {
        cachedRanges[mode]?.let { return it }
        val fallback = FALLBACK_RANGES[mode] ?: ModeRange(0, 4, 2)
        if (!allowBinder || Looper.myLooper() == Looper.getMainLooper()) {
            return fallback
        }
        val min = TouchFeatureWrapper.getModeMinValue(TouchFeatureWrapper.TOUCH_ID_PRIMARY, mode)
        val max = TouchFeatureWrapper.getModeMaxValue(TouchFeatureWrapper.TOUCH_ID_PRIMARY, mode)
        val def = TouchFeatureWrapper.getModeDefaultValue(TouchFeatureWrapper.TOUCH_ID_PRIMARY, mode)
        return if (min != null && max != null && max > min) {
            val safeDef = (def ?: fallback.def).coerceIn(min, max)
            ModeRange(min, max, safeDef).also { cachedRanges[mode] = it }
        } else {
            fallback
        }
    }

    fun isGameModeEnabled(context: Context): Boolean =
        PartsPrefs.main(context).getBoolean(KEY_GAME_MODE, false)

    fun setGameModeEnabled(context: Context, enabled: Boolean) {
        PartsPrefs.main(context).edit().putBoolean(KEY_GAME_MODE, enabled).apply()
        notifyConfigChanged(context)
    }

    fun getUpThreshold(context: Context, allowBinder: Boolean = false): Int =
        getSliderValue(
            context,
            KEY_UP_THRESHOLD,
            TouchFeatureWrapper.MODE_TOUCH_UP_THRESHOLD,
            allowBinder,
        )

    fun setUpThreshold(context: Context, value: Int) =
        setSliderValue(context, KEY_UP_THRESHOLD, TouchFeatureWrapper.MODE_TOUCH_UP_THRESHOLD, value)

    fun getTolerance(context: Context, allowBinder: Boolean = false): Int =
        getSliderValue(
            context,
            KEY_TOLERANCE,
            TouchFeatureWrapper.MODE_TOUCH_TOLERANCE,
            allowBinder,
        )

    fun setTolerance(context: Context, value: Int) =
        setSliderValue(context, KEY_TOLERANCE, TouchFeatureWrapper.MODE_TOUCH_TOLERANCE, value)

    fun getEdgeFilter(context: Context, allowBinder: Boolean = false): Int =
        getSliderValue(
            context,
            KEY_EDGE_FILTER,
            TouchFeatureWrapper.MODE_TOUCH_EDGE_FILTER,
            allowBinder,
        )

    fun setEdgeFilter(context: Context, value: Int) =
        setSliderValue(context, KEY_EDGE_FILTER, TouchFeatureWrapper.MODE_TOUCH_EDGE_FILTER, value)

    fun requestResetDefaults(context: Context) {
        PartsPrefs.main(context)
            .edit()
            .remove(KEY_UP_THRESHOLD)
            .remove(KEY_TOLERANCE)
            .remove(KEY_EDGE_FILTER)
            .apply()
        TouchGestureService.startService(context)
        context.sendBroadcast(Intent(ACTION_RESET_DEFAULTS).setPackage(context.packageName))
    }

    fun apply(context: Context) {
        val enabled = isGameModeEnabled(context)
        if (DEBUG) Log.d(TAG, "apply gameMode=$enabled")
        if (!enabled) {
            TouchFeatureWrapper.setModeValue(
                TouchFeatureWrapper.TOUCH_ID_PRIMARY,
                TouchFeatureWrapper.MODE_TOUCH_GAME_MODE,
                0,
            )
            return
        }
        TouchFeatureWrapper.setModeValue(
            TouchFeatureWrapper.TOUCH_ID_PRIMARY,
            TouchFeatureWrapper.MODE_TOUCH_GAME_MODE,
            1,
        )
        applyMode(
            TouchFeatureWrapper.MODE_TOUCH_UP_THRESHOLD,
            getUpThreshold(context, allowBinder = true),
        )
        applyMode(
            TouchFeatureWrapper.MODE_TOUCH_TOLERANCE,
            getTolerance(context, allowBinder = true),
        )
        applyMode(
            TouchFeatureWrapper.MODE_TOUCH_EDGE_FILTER,
            getEdgeFilter(context, allowBinder = true),
        )
    }

    fun applyResetDefaults(context: Context) {
        if (DEBUG) Log.d(TAG, "applyResetDefaults")
        // Only reset individual tuning modes (2, 3, 7); never mode 0.
        TouchFeatureWrapper.modeReset(
            TouchFeatureWrapper.TOUCH_ID_PRIMARY,
            TouchFeatureWrapper.MODE_TOUCH_UP_THRESHOLD,
        )
        TouchFeatureWrapper.modeReset(
            TouchFeatureWrapper.TOUCH_ID_PRIMARY,
            TouchFeatureWrapper.MODE_TOUCH_TOLERANCE,
        )
        TouchFeatureWrapper.modeReset(
            TouchFeatureWrapper.TOUCH_ID_PRIMARY,
            TouchFeatureWrapper.MODE_TOUCH_EDGE_FILTER,
        )
        apply(context)
    }

    private fun getSliderValue(
        context: Context,
        key: String,
        mode: Int,
        allowBinder: Boolean,
    ): Int {
        val range = getModeRange(mode, allowBinder = allowBinder)
        val raw = PartsPrefs.main(context).getInt(key, Int.MIN_VALUE)
        return if (raw == Int.MIN_VALUE) range.def else raw.coerceIn(range.min, range.max)
    }

    private fun setSliderValue(context: Context, key: String, mode: Int, value: Int) {
        val range = getModeRange(mode, allowBinder = false)
        PartsPrefs.main(context).edit().putInt(key, value.coerceIn(range.min, range.max)).apply()
        notifyConfigChanged(context)
    }

    private fun applyMode(mode: Int, value: Int) {
        val range = getModeRange(mode, allowBinder = true)
        TouchFeatureWrapper.setModeValue(
            TouchFeatureWrapper.TOUCH_ID_PRIMARY,
            mode,
            value.coerceIn(range.min, range.max),
        )
    }

    private fun notifyConfigChanged(context: Context) {
        TouchGestureService.startService(context)
        context.sendBroadcast(Intent(ACTION_TUNING_CHANGED).setPackage(context.packageName))
    }
}
