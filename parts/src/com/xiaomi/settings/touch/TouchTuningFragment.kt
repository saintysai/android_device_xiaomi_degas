/*
 * SPDX-FileCopyrightText: The LineageOS Project
 * SPDX-License-Identifier: Apache-2.0
 */

package com.xiaomi.settings.touch

import android.content.SharedPreferences
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import androidx.preference.Preference
import com.android.settingslib.widget.MainSwitchPreference
import com.android.settingslib.widget.SettingsBasePreferenceFragment
import com.android.settingslib.widget.SliderPreference
import com.xiaomi.settings.PartsPrefs
import com.xiaomi.settings.R
import com.xiaomi.settings.touch.TouchTuningController.TuningParam
import java.util.concurrent.ExecutorService
import java.util.concurrent.Executors

class TouchTuningFragment :
    SettingsBasePreferenceFragment(),
    Preference.OnPreferenceChangeListener,
    Preference.OnPreferenceClickListener {

    private val mainHandler = Handler(Looper.getMainLooper())
    private val sliders = LinkedHashMap<TuningParam, SliderPreference>()
    private var rangeExecutor: ExecutorService? = null
    private var rangeWarmInFlight = false

    private var gameModeSwitch: MainSwitchPreference? = null
    private var resetPref: Preference? = null

    private val prefsListener =
        SharedPreferences.OnSharedPreferenceChangeListener { _, _ ->
            if (isAdded && view != null) {
                syncUi()
            }
        }

    override fun onCreatePreferences(savedInstanceState: Bundle?, rootKey: String?) {
        setPreferencesFromResource(R.xml.touch_tuning, rootKey)
        val context = requireContext()
        val enabled = TouchTuningController.isGameModeEnabled(context)

        gameModeSwitch =
            findPreference<MainSwitchPreference>(KEY_GAME_MODE)?.apply {
                isChecked = enabled
                onPreferenceChangeListener = this@TouchTuningFragment
            }

        sliders.clear()
        for (param in TuningParam.entries) {
            findPreference<SliderPreference>(param.prefKey)?.let { slider ->
                slider.configureSlider(
                    param = param,
                    current = TouchTuningController.getValue(context, param, allowBinder = false),
                    enabled = enabled,
                )
                sliders[param] = slider
            }
        }

        resetPref =
            findPreference<Preference>(KEY_RESET)?.apply {
                onPreferenceClickListener = this@TouchTuningFragment
            }

        refreshRangesAsyncIfNeeded()
    }

    override fun onStart() {
        super.onStart()
        val context = context ?: return
        PartsPrefs.main(context).registerOnSharedPreferenceChangeListener(prefsListener)
        syncUi()
    }

    override fun onResume() {
        super.onResume()
        syncUi()
        refreshRangesAsyncIfNeeded()
    }

    override fun onStop() {
        context?.let { PartsPrefs.main(it).unregisterOnSharedPreferenceChangeListener(prefsListener) }
        super.onStop()
    }

    override fun onDestroyView() {
        rangeWarmInFlight = false
        rangeExecutor?.shutdownNow()
        rangeExecutor = null
        mainHandler.removeCallbacksAndMessages(null)
        gameModeSwitch?.onPreferenceChangeListener = null
        resetPref?.onPreferenceClickListener = null
        for (slider in sliders.values) {
            slider.onPreferenceChangeListener = null
        }
        sliders.clear()
        gameModeSwitch = null
        resetPref = null
        super.onDestroyView()
    }

    override fun onPreferenceChange(preference: Preference, newValue: Any?): Boolean {
        val context = context ?: return false
        if (preference.key == KEY_GAME_MODE) {
            val enabled = newValue as? Boolean ?: return false
            TouchTuningController.setGameModeEnabled(context, enabled)
            setSlidersEnabled(enabled)
            return true
        }
        val param = TuningParam.fromPrefKey(preference.key) ?: return false
        val raw = (newValue as? Number)?.toInt() ?: return false
        val range = TouchTuningController.getModeRange(param, allowBinder = false)
        val clamped = range.clamp(raw)
        TouchTuningController.setValue(context, param, clamped)
        if (clamped != raw) {
            sliders[param]?.value = clamped
            return false
        }
        return true
    }

    override fun onPreferenceClick(preference: Preference): Boolean {
        if (preference.key != KEY_RESET) return false
        val context = context ?: return false
        TouchTuningController.requestResetDefaults(context)
        syncUi()
        return true
    }

    private fun refreshRangesAsyncIfNeeded() {
        if (TouchTuningController.hasCachedRanges() || rangeWarmInFlight) return
        rangeWarmInFlight = true
        rangeExecutor?.shutdownNow()
        val executor = Executors.newSingleThreadExecutor()
        rangeExecutor = executor
        runCatching {
            executor.execute {
                try {
                    TouchTuningController.warmModeRanges()
                } finally {
                    mainHandler.post {
                        if (rangeExecutor !== executor) return@post
                        rangeWarmInFlight = false
                        if (!isAdded || view == null) return@post
                        applySliderBounds()
                        syncUi()
                    }
                }
            }
        }.onFailure {
            if (rangeExecutor === executor) {
                rangeWarmInFlight = false
                rangeExecutor = null
            }
            executor.shutdownNow()
        }
    }

    private fun applySliderBounds() {
        for ((param, slider) in sliders) {
            slider.applyRange(param)
        }
    }

    private fun SliderPreference.applyRange(param: TuningParam): TouchTuningController.ModeRange {
        val range = TouchTuningController.getModeRange(param, allowBinder = false)
        val safeMin = range.min
        val safeMax = range.max.coerceAtLeast(safeMin + 1)
        val clamped = value.coerceIn(safeMin, safeMax)
        if (safeMin < max) {
            min = safeMin
            max = safeMax
        } else {
            max = safeMax
            min = safeMin
        }
        value = clamped
        return range
    }

    private fun SliderPreference.configureSlider(
        param: TuningParam,
        current: Int,
        enabled: Boolean,
    ) {
        val range = applyRange(param)
        sliderIncrement = 1
        setTickVisible(true)
        setHapticFeedbackMode(SliderPreference.HAPTIC_FEEDBACK_MODE_ON_TICKS)
        setShowSliderValue(true)
        setUpdatesContinuously(false)
        setTextStart(R.string.touch_tuning_low)
        setTextEnd(R.string.touch_tuning_high)
        value = range.clamp(current)
        isEnabled = enabled
        onPreferenceChangeListener = this@TouchTuningFragment
    }

    private fun setSlidersEnabled(enabled: Boolean) {
        for (slider in sliders.values) {
            slider.isEnabled = enabled
        }
    }

    private fun syncUi() {
        val context = context ?: return
        val enabled = TouchTuningController.isGameModeEnabled(context)
        gameModeSwitch?.isChecked = enabled
        setSlidersEnabled(enabled)
        for ((param, slider) in sliders) {
            val range = slider.applyRange(param)
            val target =
                range.clamp(TouchTuningController.getValue(context, param, allowBinder = false))
            if (slider.value != target) {
                slider.value = target
            }
        }
    }

    companion object {
        private const val KEY_GAME_MODE = "touch_game_mode"
        private const val KEY_RESET = "touch_tuning_reset"
    }
}
