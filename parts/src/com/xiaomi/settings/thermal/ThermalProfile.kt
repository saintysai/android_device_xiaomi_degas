// SPDX-FileCopyrightText: The LineageOS Project
// SPDX-License-Identifier: Apache-2.0

package com.xiaomi.settings.thermal

import com.xiaomi.settings.R

enum class ThermalProfile(
    val sconfig: Int,
    val prefValue: String,
    val labelRes: Int,
    val isGlobal: Boolean,
) {
    DEFAULT(50, "50", R.string.thermal_profile_default, true),
    BALANCED(0, "0", R.string.thermal_profile_balanced, true),
    GAMING(18, "18", R.string.thermal_profile_gaming, true),
    PERFORMANCE(6, "6", R.string.thermal_profile_performance, true),
    CAMERA(15, "15", R.string.thermal_profile_camera, false),
    VIDEO(11, "11", R.string.thermal_profile_video, false),
    NAVIGATION(10, "10", R.string.thermal_profile_navigation, false),
    POWER_SAVER(5, "5", R.string.thermal_profile_power_saver, false);

    companion object {
        const val SCONFIG_CHARGE_SCREEN_OFF = 27
        const val SCONFIG_CHARGE_SCREEN_ON = 0

        val DEFAULT_BASELINE: ThermalProfile = PERFORMANCE
        val globalEntries: List<ThermalProfile> = entries.filter { it.isGlobal }

        fun fromSconfig(value: Int): ThermalProfile? =
            entries.find { it.sconfig == value }

        fun fromPrefValue(value: String?): ThermalProfile? =
            entries.find { it.prefValue == value }

        fun fromGlobalPrefValue(value: String?): ThermalProfile =
            globalEntries.find { it.prefValue == value } ?: DEFAULT_BASELINE

        fun nextGlobal(current: ThermalProfile): ThermalProfile {
            val idx = globalEntries.indexOf(current)
            return if (idx < 0) {
                DEFAULT_BASELINE
            } else {
                globalEntries[(idx + 1) % globalEntries.size]
            }
        }
    }
}
