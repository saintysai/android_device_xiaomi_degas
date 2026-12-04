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

    data class ModeRange(val min: Int, val max: Int, val def: Int) {
        fun clamp(value: Int): Int = value.coerceIn(min, max)
    }

    enum class TuningParam(
        val prefKey: String,
        val halMode: Int,
        val fallbackRange: ModeRange,
    ) {
        UP_THRESHOLD(
            KEY_UP_THRESHOLD,
            TouchFeatureWrapper.MODE_TOUCH_UP_THRESHOLD,
            ModeRange(0, 4, 3),
        ),
        TOLERANCE(
            KEY_TOLERANCE,
            TouchFeatureWrapper.MODE_TOUCH_TOLERANCE,
            ModeRange(0, 4, 2),
        ),
        EDGE_FILTER(
            KEY_EDGE_FILTER,
            TouchFeatureWrapper.MODE_TOUCH_EDGE_FILTER,
            ModeRange(0, 3, 2),
        );

        companion object {
            fun fromPrefKey(key: String?): TuningParam? = entries.find { it.prefKey == key }

            fun fromHalMode(mode: Int): TuningParam? = entries.find { it.halMode == mode }
        }
    }

    private val cachedRanges = ConcurrentHashMap<TuningParam, ModeRange>()

    fun hasCachedRanges(): Boolean = TuningParam.entries.all { cachedRanges.containsKey(it) }

    fun warmModeRanges() {
        if (Looper.myLooper() == Looper.getMainLooper()) {
            Log.w(TAG, "warmModeRanges() skipped on main thread")
            return
        }
        for (param in TuningParam.entries) {
            getModeRange(param, allowBinder = true)
        }
    }

    fun getModeRange(param: TuningParam, allowBinder: Boolean = true): ModeRange {
        cachedRanges[param]?.let { return it }
        val fallback = param.fallbackRange
        if (!allowBinder || Looper.myLooper() == Looper.getMainLooper()) {
            return fallback
        }
        val min =
            TouchFeatureWrapper.getModeMinValue(
                TouchFeatureWrapper.TOUCH_ID_PRIMARY,
                param.halMode,
            )
        val max =
            TouchFeatureWrapper.getModeMaxValue(
                TouchFeatureWrapper.TOUCH_ID_PRIMARY,
                param.halMode,
            )
        val def =
            TouchFeatureWrapper.getModeDefaultValue(
                TouchFeatureWrapper.TOUCH_ID_PRIMARY,
                param.halMode,
            )
        return if (min != null && max != null && max > min) {
            val safeDef = (def ?: fallback.def).coerceIn(min, max)
            ModeRange(min, max, safeDef).also { cachedRanges[param] = it }
        } else {
            fallback
        }
    }

    fun getModeRange(mode: Int, allowBinder: Boolean = true): ModeRange =
        TuningParam.fromHalMode(mode)?.let { getModeRange(it, allowBinder) } ?: ModeRange(0, 4, 2)

    fun isGameModeEnabled(context: Context): Boolean =
        PartsPrefs.main(context).getBoolean(KEY_GAME_MODE, false)

    fun setGameModeEnabled(context: Context, enabled: Boolean) {
        PartsPrefs.main(context).edit().putBoolean(KEY_GAME_MODE, enabled).apply()
        notifyConfigChanged(context)
    }

    fun getValue(context: Context, param: TuningParam, allowBinder: Boolean = false): Int {
        val range = getModeRange(param, allowBinder = allowBinder)
        val raw = PartsPrefs.main(context).getInt(param.prefKey, Int.MIN_VALUE)
        return if (raw == Int.MIN_VALUE) range.def else range.clamp(raw)
    }

    fun setValue(context: Context, param: TuningParam, value: Int) {
        val range = getModeRange(param, allowBinder = false)
        PartsPrefs.main(context).edit().putInt(param.prefKey, range.clamp(value)).apply()
        notifyConfigChanged(context)
    }

    fun getUpThreshold(context: Context, allowBinder: Boolean = false): Int =
        getValue(context, TuningParam.UP_THRESHOLD, allowBinder)

    fun setUpThreshold(context: Context, value: Int) =
        setValue(context, TuningParam.UP_THRESHOLD, value)

    fun getTolerance(context: Context, allowBinder: Boolean = false): Int =
        getValue(context, TuningParam.TOLERANCE, allowBinder)

    fun setTolerance(context: Context, value: Int) =
        setValue(context, TuningParam.TOLERANCE, value)

    fun getEdgeFilter(context: Context, allowBinder: Boolean = false): Int =
        getValue(context, TuningParam.EDGE_FILTER, allowBinder)

    fun setEdgeFilter(context: Context, value: Int) =
        setValue(context, TuningParam.EDGE_FILTER, value)

    fun requestResetDefaults(context: Context) {
        val editor = PartsPrefs.main(context).edit()
        for (param in TuningParam.entries) {
            editor.remove(param.prefKey)
        }
        editor.apply()
        TouchGestureService.startService(context)
        context.sendBroadcast(Intent(ACTION_RESET_DEFAULTS).setPackage(context.packageName))
    }

    fun apply(context: Context) {
        val enabled = isGameModeEnabled(context)
        if (DEBUG) Log.d(TAG, "apply gameMode=$enabled")
        if (!enabled) {
            TouchFeatureWrapper.setModeEnabled(TouchFeatureWrapper.MODE_TOUCH_GAME_MODE, false)
            return
        }
        TouchFeatureWrapper.setModeEnabled(TouchFeatureWrapper.MODE_TOUCH_GAME_MODE, true)
        for (param in TuningParam.entries) {
            applyParam(param, getValue(context, param, allowBinder = true))
        }
    }

    fun applyResetDefaults(context: Context) {
        if (DEBUG) Log.d(TAG, "applyResetDefaults")
        for (param in TuningParam.entries) {
            TouchFeatureWrapper.modeReset(TouchFeatureWrapper.TOUCH_ID_PRIMARY, param.halMode)
        }
        apply(context)
    }

    private fun applyParam(param: TuningParam, value: Int) {
        val range = getModeRange(param, allowBinder = true)
        TouchFeatureWrapper.setModeValue(
            TouchFeatureWrapper.TOUCH_ID_PRIMARY,
            param.halMode,
            range.clamp(value),
        )
    }

    private fun notifyConfigChanged(context: Context) {
        TouchGestureService.startService(context)
        context.sendBroadcast(Intent(ACTION_TUNING_CHANGED).setPackage(context.packageName))
    }
}
