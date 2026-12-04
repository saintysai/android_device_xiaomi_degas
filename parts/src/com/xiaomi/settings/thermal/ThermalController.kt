/*
 * SPDX-FileCopyrightText: The LineageOS Project
 * SPDX-License-Identifier: Apache-2.0
 */

package com.xiaomi.settings.thermal

import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.os.BatteryManager
import android.service.quicksettings.TileService
import android.util.Log
import com.xiaomi.settings.PartsPrefs
import com.xiaomi.settings.utils.SysfsUtils

object ThermalController {
    private const val TAG = "ThermalController"
    private val DEBUG = Log.isLoggable(TAG, Log.DEBUG)

    private const val KEY_THERMAL_PROFILE = "thermal_profile"
    private const val KEY_SMART_CHARGING_THERMAL = "smart_charging_thermal"
    private const val KEY_PER_APP_ENABLED = "per_app_thermal_enabled"

    private const val SCONFIG_NODE = "/sys/class/thermal/thermal_message/sconfig"

    const val ACTION_CONFIG_CHANGED = "com.xiaomi.settings.thermal.CONFIG_CHANGED"

    @Volatile private var supportedCached = false

    val DEFAULT_BASELINE_PROFILE: ThermalProfile = ThermalProfile.DEFAULT_BASELINE

    fun warmSupported(): Boolean = isSupported()

    fun isSupported(): Boolean {
        if (supportedCached) return true
        val exists = SysfsUtils.exists(SCONFIG_NODE)
        if (exists) {
            supportedCached = true
        }
        return exists
    }

    fun isActivelyCharging(context: Context): Boolean {
        val batteryIntent =
            runCatching {
                context.registerReceiver(null, IntentFilter(Intent.ACTION_BATTERY_CHANGED))
            }.getOrNull()
        val status =
            batteryIntent?.getIntExtra(
                BatteryManager.EXTRA_STATUS,
                BatteryManager.BATTERY_STATUS_UNKNOWN,
            ) ?: BatteryManager.BATTERY_STATUS_UNKNOWN
        return status == BatteryManager.BATTERY_STATUS_CHARGING
    }

    fun isChargingOverrideActive(context: Context): Boolean =
        isSmartChargingThermalEnabled(context) && isActivelyCharging(context)

    fun getSelectedProfile(context: Context): ThermalProfile =
        ThermalProfile.fromGlobalPrefValue(
            PartsPrefs.main(context).getString(KEY_THERMAL_PROFILE, null)
        )

    fun setSelectedProfile(context: Context, profile: ThermalProfile) {
        val target = if (profile.isGlobal) profile else DEFAULT_BASELINE_PROFILE
        PartsPrefs.main(context).edit().putString(KEY_THERMAL_PROFILE, target.prefValue).apply()
        notifyConfigChanged(context)
        requestTileSync(context)
    }

    fun isSmartChargingThermalEnabled(context: Context): Boolean =
        PartsPrefs.main(context).getBoolean(KEY_SMART_CHARGING_THERMAL, false)

    fun setSmartChargingThermalEnabled(context: Context, enabled: Boolean) {
        PartsPrefs.main(context).edit().putBoolean(KEY_SMART_CHARGING_THERMAL, enabled).apply()
        notifyConfigChanged(context)
        requestTileSync(context)
    }

    fun isPerAppEnabled(context: Context): Boolean =
        PartsPrefs.main(context).getBoolean(KEY_PER_APP_ENABLED, false)

    fun setPerAppEnabled(context: Context, enabled: Boolean) {
        PartsPrefs.main(context).edit().putBoolean(KEY_PER_APP_ENABLED, enabled).apply()
        notifyConfigChanged(context)
    }

    fun getAppProfile(context: Context, packageName: String): ThermalProfile? =
        ThermalProfile.fromPrefValue(
            PartsPrefs.perAppThermal(context).getString(packageName, null)
        )

    fun setAppProfile(context: Context, packageName: String, profile: ThermalProfile?) {
        val editor = PartsPrefs.perAppThermal(context).edit()
        if (profile == null) {
            editor.remove(packageName)
        } else {
            editor.putString(packageName, profile.prefValue)
        }
        editor.apply()
        notifyConfigChanged(context)
    }

    fun getAllAppProfiles(context: Context): Map<String, ThermalProfile> {
        val result = HashMap<String, ThermalProfile>()
        for ((pkg, raw) in PartsPrefs.perAppThermal(context).all) {
            val profile = ThermalProfile.fromPrefValue(raw as? String) ?: continue
            result[pkg] = profile
        }
        return result
    }

    fun getCustomizedAppCount(context: Context): Int = getAllAppProfiles(context).size

    fun prunePackages(context: Context, installedPackages: Set<String>) {
        val current = PartsPrefs.perAppThermal(context).all.keys
        val stale = current.filter { it !in installedPackages }
        if (stale.isEmpty()) return
        val editor = PartsPrefs.perAppThermal(context).edit()
        stale.forEach { editor.remove(it) }
        editor.apply()
        notifyConfigChanged(context)
    }

    fun clearAllAppProfiles(context: Context) {
        PartsPrefs.perAppThermal(context).edit().clear().apply()
        notifyConfigChanged(context)
    }

    fun resolveScenario(
        context: Context,
        isCharging: Boolean,
        isScreenOn: Boolean,
        foregroundPackage: String? = null,
    ): Int {
        if (isCharging && isSmartChargingThermalEnabled(context)) {
            return if (isScreenOn) {
                ThermalProfile.SCONFIG_CHARGE_SCREEN_ON
            } else {
                ThermalProfile.SCONFIG_CHARGE_SCREEN_OFF
            }
        }
        if (!isScreenOn) {
            return getSelectedProfile(context).sconfig
        }
        if (isPerAppEnabled(context) && !foregroundPackage.isNullOrEmpty()) {
            getAppProfile(context, foregroundPackage)?.let { return it.sconfig }
        }
        return getSelectedProfile(context).sconfig
    }

    fun applyEffectiveProfile(
        context: Context,
        isCharging: Boolean,
        isScreenOn: Boolean,
        foregroundPackage: String? = null,
        force: Boolean = false,
    ): Boolean {
        val target = resolveScenario(context, isCharging, isScreenOn, foregroundPackage)
        return writeScenario(target, force)
    }

    fun readCurrentSconfig(): Int? =
        if (isSupported()) SysfsUtils.readInt(SCONFIG_NODE) else null

    fun readCurrentProfile(): ThermalProfile? =
        readCurrentSconfig()?.let { ThermalProfile.fromSconfig(it) }

    fun writeProfile(profile: ThermalProfile, force: Boolean = false): Boolean =
        writeScenario(profile.sconfig, force)

    fun writeScenario(scenario: Int, force: Boolean = false): Boolean {
        if (!isSupported()) {
            if (DEBUG) Log.d(TAG, "$SCONFIG_NODE not present, skipping")
            return false
        }
        if (!force) {
            val current = SysfsUtils.readInt(SCONFIG_NODE)
            if (current == scenario) {
                return true
            }
        }
        if (DEBUG) Log.d(TAG, "writing sconfig=$scenario (force=$force)")
        return SysfsUtils.writeInt(SCONFIG_NODE, scenario)
    }

    fun requestTileSync(context: Context) {
        runCatching {
            TileService.requestListeningState(
                context,
                ComponentName(context, ThermalTileService::class.java),
            )
        }
    }

    private fun notifyConfigChanged(context: Context) {
        ThermalService.startService(context)
        context.sendBroadcast(Intent(ACTION_CONFIG_CHANGED).setPackage(context.packageName))
    }
}
