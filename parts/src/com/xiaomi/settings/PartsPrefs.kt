/*
 * SPDX-FileCopyrightText: The LineageOS Project
 * SPDX-License-Identifier: Apache-2.0
 */

package com.xiaomi.settings

import android.content.Context
import android.content.SharedPreferences

internal object PartsPrefs {
    const val MAIN_PREFS_NAME = "xiaomi_parts_prefs"
    const val PER_APP_THERMAL_PREFS_NAME = "xiaomi_parts_per_app_thermal"

    private fun deviceContext(context: Context): Context =
        if (context.isDeviceProtectedStorage) {
            context
        } else {
            context.createDeviceProtectedStorageContext()
        }

    fun main(context: Context): SharedPreferences =
        deviceContext(context).getSharedPreferences(MAIN_PREFS_NAME, Context.MODE_PRIVATE)

    fun perAppThermal(context: Context): SharedPreferences =
        deviceContext(context).getSharedPreferences(
            PER_APP_THERMAL_PREFS_NAME,
            Context.MODE_PRIVATE,
        )
}
