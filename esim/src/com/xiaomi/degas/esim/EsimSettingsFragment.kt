/*
 * SPDX-FileCopyrightText: The LineageOS Project
 * SPDX-License-Identifier: Apache-2.0
 */

package com.xiaomi.degas.esim

import android.app.AlertDialog
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.widget.Toast
import androidx.preference.Preference
import com.android.settingslib.widget.FooterPreference
import com.android.settingslib.widget.MainSwitchPreference
import com.android.settingslib.widget.SettingsBasePreferenceFragment

class EsimSettingsFragment :
    SettingsBasePreferenceFragment(),
    Preference.OnPreferenceChangeListener {
    private val controller by lazy { EsimController.getInstance(requireContext()) }
    private val mainHandler = Handler(Looper.getMainLooper())
    private var switchBar: MainSwitchPreference? = null
    private var activeDialog: AlertDialog? = null

    private val refreshRunnable = Runnable {
        if (isAdded) {
            syncState()
        }
    }

    override fun onCreatePreferences(savedInstanceState: Bundle?, rootKey: String?) {
        setPreferencesFromResource(R.xml.esim_settings, rootKey)

        switchBar =
            findPreference<MainSwitchPreference>(KEY_ESIM_ENABLE)?.apply {
                onPreferenceChangeListener = this@EsimSettingsFragment
            }

        findPreference<FooterPreference>(KEY_ESIM_FOOTER)?.title =
            getString(R.string.esim_footer_note)

        syncState()
    }

    override fun onResume() {
        super.onResume()
        syncState()
    }

    override fun onDestroyView() {
        mainHandler.removeCallbacks(refreshRunnable)
        activeDialog?.dismiss()
        activeDialog = null
        switchBar = null
        super.onDestroyView()
    }

    override fun onPreferenceChange(preference: Preference, newValue: Any?): Boolean {
        if (preference.key != KEY_ESIM_ENABLE) {
            return true
        }
        val enableEsim = newValue as? Boolean ?: return false
        if (!enableEsim && controller.hasActiveEsimProfile()) {
            activeDialog?.dismiss()
            activeDialog =
                AlertDialog.Builder(requireContext())
                    .setTitle(R.string.esim_warning_title)
                    .setMessage(R.string.esim_warning_message)
                    .setPositiveButton(android.R.string.ok, null)
                    .show()
            return false
        }

        if (!controller.setEsimEnabled(enableEsim)) {
            Toast.makeText(requireContext(), R.string.esim_switch_failed, Toast.LENGTH_SHORT).show()
            syncState()
            return false
        }

        switchBar?.isEnabled = false
        mainHandler.removeCallbacks(refreshRunnable)
        mainHandler.postDelayed(refreshRunnable, REFRESH_DELAY_MS)
        mainHandler.postDelayed(refreshRunnable, REFRESH_RETRY_DELAY_MS)
        return true
    }

    private fun syncState() {
        val bar = switchBar ?: return
        bar.isChecked = controller.isEsimEnabled()
        bar.isEnabled = controller.isServiceAvailable()
    }

    companion object {
        private const val KEY_ESIM_ENABLE = "esim_enable"
        private const val KEY_ESIM_FOOTER = "esim_footer"
        private const val REFRESH_DELAY_MS = 3_000L
        private const val REFRESH_RETRY_DELAY_MS = 6_000L
    }
}
