/*
 * SPDX-FileCopyrightText: The LineageOS Project
 * SPDX-License-Identifier: Apache-2.0
 */

package com.xiaomi.settings.touch

import android.os.Bundle
import android.os.Handler
import android.os.Looper
import androidx.preference.Preference
import com.android.settingslib.widget.MainSwitchPreference
import com.android.settingslib.widget.SettingsBasePreferenceFragment
import com.android.settingslib.widget.SliderPreference
import com.xiaomi.settings.R
import com.xiaomi.settings.touch.TouchTuningController.Tuning
import java.util.EnumMap
import java.util.concurrent.ExecutorService
import java.util.concurrent.Executors

class TouchTuningFragment :
    SettingsBasePreferenceFragment(),
    Preference.OnPreferenceChangeListener,
    Preference.OnPreferenceClickListener {
    private val mainHandler = Handler(Looper.getMainLooper())
    private var rangeExecutor: ExecutorService? = null
    private var rangeWarmInFlight = false

    private var gameModeSwitch: MainSwitchPreference? = null
    private val sliders = EnumMap<Tuning, SliderPreference>(Tuning::class.java)
    private var resetPref: Preference? = null

    override fun onCreatePreferences(savedInstanceState: Bundle?, rootKey: String?) {
        setPreferencesFromResource(R.xml.touch_tuning, rootKey)
        val context = requireContext()
        val enabled = TouchTuningController.isGameModeEnabled(context)

        gameModeSwitch =
            findPreference<MainSwitchPreference>(KEY_GAME_MODE)?.apply {
                isChecked = enabled
                onPreferenceChangeListener = this@TouchTuningFragment
            }

        for (tuning in Tuning.entries) {
            val slider = findPreference<SliderPreference>(tuning.key) ?: continue
            sliders[tuning] = slider
            slider.applyRange(tuning)
            slider.sliderIncrement = 1
            slider.setTickVisible(true)
            slider.setHapticFeedbackMode(SliderPreference.HAPTIC_FEEDBACK_MODE_ON_TICKS)
            slider.setShowSliderValue(true)
            slider.setUpdatesContinuously(false)
            slider.setTextStart(R.string.touch_tuning_low)
            slider.setTextEnd(R.string.touch_tuning_high)
            slider.value = TouchTuningController.getValue(context, tuning)
            slider.isEnabled = enabled
            slider.onPreferenceChangeListener = this
        }

        resetPref =
            findPreference<Preference>(KEY_RESET)?.apply {
                onPreferenceClickListener = this@TouchTuningFragment
            }

        refreshRangesAsyncIfNeeded()
    }

    override fun onResume() {
        super.onResume()
        syncUi()
        refreshRangesAsyncIfNeeded()
    }

    override fun onDestroyView() {
        rangeWarmInFlight = false
        rangeExecutor?.shutdownNow()
        rangeExecutor = null
        mainHandler.removeCallbacksAndMessages(null)
        gameModeSwitch = null
        sliders.clear()
        resetPref = null
        super.onDestroyView()
    }

    override fun onPreferenceChange(preference: Preference, newValue: Any?): Boolean {
        val context = requireContext()
        if (preference.key == KEY_GAME_MODE) {
            val enabled = newValue as? Boolean ?: return false
            TouchTuningController.setGameModeEnabled(context, enabled)
            setSlidersEnabled(enabled)
            return true
        }
        val tuning = Tuning.entries.find { it.key == preference.key } ?: return false
        TouchTuningController.setValue(context, tuning, newValue as? Int ?: return false)
        return true
    }

    override fun onPreferenceClick(preference: Preference): Boolean {
        if (preference.key != KEY_RESET) return false
        TouchTuningController.requestResetDefaults(requireContext())
        syncUi()
        return true
    }

    private fun refreshRangesAsyncIfNeeded() {
        if (TouchTuningController.hasLoadedRanges() || rangeWarmInFlight) return
        rangeWarmInFlight = true
        rangeExecutor?.shutdownNow()
        val executor = Executors.newSingleThreadExecutor()
        rangeExecutor = executor
        executor.execute {
            try {
                TouchTuningController.loadRanges()
            } finally {
                mainHandler.post {
                    rangeWarmInFlight = false
                    if (!isAdded || view == null) return@post
                    sliders.forEach { (tuning, slider) -> slider.applyRange(tuning) }
                    syncUi()
                }
            }
        }
    }

    private fun SliderPreference.applyRange(tuning: Tuning) {
        val range = TouchTuningController.getRange(tuning)
        min = 0
        max = range.max
        min = range.min
    }

    private fun setSlidersEnabled(enabled: Boolean) {
        sliders.values.forEach { it.isEnabled = enabled }
    }

    private fun syncUi() {
        val context = context ?: return
        val enabled = TouchTuningController.isGameModeEnabled(context)
        gameModeSwitch?.isChecked = enabled
        setSlidersEnabled(enabled)
        sliders.forEach { (tuning, slider) ->
            slider.value = TouchTuningController.getValue(context, tuning)
        }
    }

    companion object {
        private const val KEY_GAME_MODE = "touch_game_mode"
        private const val KEY_RESET = "touch_tuning_reset"
    }
}
