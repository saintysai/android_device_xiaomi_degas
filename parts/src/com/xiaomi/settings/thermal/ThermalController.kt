/*
 * SPDX-FileCopyrightText: The LineageOS Project
 * SPDX-License-Identifier: Apache-2.0
 */

package com.xiaomi.settings.thermal

import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.content.pm.ApplicationInfo
import android.content.pm.PackageManager
import android.os.BatteryManager
import android.service.quicksettings.TileService
import android.util.Log
import android.util.LruCache
import com.xiaomi.settings.PartsPrefs
import com.xiaomi.settings.R
import com.xiaomi.settings.startWorker
import java.io.File

object ThermalController {
    private const val TAG = "ThermalController"
    private val DEBUG = Log.isLoggable(TAG, Log.DEBUG)

    private const val KEY_THERMAL_PROFILE = "thermal_profile"
    private const val KEY_SMART_CHARGING_THERMAL = "smart_charging_thermal"
    private const val KEY_PER_APP_ENABLED = "per_app_thermal_enabled"

    private const val SCONFIG_NODE = "/sys/class/thermal/thermal_message/sconfig"

    const val ACTION_CONFIG_CHANGED = "com.xiaomi.settings.thermal.CONFIG_CHANGED"

    private const val SCENARIO_CHARGE_SCREEN_OFF = 27
    private const val SCENARIO_CHARGE_SCREEN_ON = 0
    private const val AUTO_PROFILE_NONE = -1

    private val CAMERA_PACKAGES =
        setOf(
            "com.android.camera",
            "com.google.android.GoogleCamera",
            "org.lineageos.aperture",
            "com.xiaomi.camera",
        )

    private val autoProfileCache = LruCache<String, Int>(64)

    @Volatile private var supportedCached = false

    enum class ThermalProfile(
        val scenario: Int,
        val prefValue: String,
        val labelRes: Int,
        val isGlobal: Boolean,
    ) {
        BALANCED(0, "0", R.string.thermal_profile_balanced, true),
        GAMING(19, "19", R.string.thermal_profile_gaming, true),
        GAMING_HEAVY(20, "20", R.string.thermal_profile_gaming_heavy, true),
        PERFORMANCE(6, "6", R.string.thermal_profile_performance, true),
        DEFAULT(50, "50", R.string.thermal_profile_default, true),
        GAMING_TOURNAMENT(18, "18", R.string.thermal_profile_gaming_tournament, false),
        CAMERA(15, "15", R.string.thermal_profile_camera, false),
        VIDEO(11, "11", R.string.thermal_profile_video, false),
        NAVIGATION(10, "10", R.string.thermal_profile_navigation, false),
        POWER_SAVER(5, "5", R.string.thermal_profile_power_saver, false);

        companion object {
            val globalEntries: List<ThermalProfile> = entries.filter { it.isGlobal }

            fun fromScenario(scenario: Int): ThermalProfile? =
                entries.find { it.scenario == scenario }

            fun fromPrefValue(value: String?): ThermalProfile? =
                entries.find { it.prefValue == value }

            fun fromGlobalPrefValue(value: String?): ThermalProfile {
                if (value == "18") return GAMING
                return globalEntries.find { it.prefValue == value } ?: DEFAULT_BASELINE_PROFILE
            }

            fun nextGlobal(current: ThermalProfile): ThermalProfile {
                val idx = globalEntries.indexOf(current)
                return if (idx < 0) {
                    DEFAULT_BASELINE_PROFILE
                } else {
                    globalEntries[(idx + 1) % globalEntries.size]
                }
            }
        }
    }

    val DEFAULT_BASELINE_PROFILE: ThermalProfile = ThermalProfile.DEFAULT

    fun isSupported(): Boolean {
        if (supportedCached) return true
        val exists = File(SCONFIG_NODE).exists()
        if (exists) {
            supportedCached = true
        }
        return exists
    }

    fun isActivelyCharging(context: Context): Boolean {
        val batteryIntent =
            context.registerReceiver(null, IntentFilter(Intent.ACTION_BATTERY_CHANGED))
        val status =
            batteryIntent?.getIntExtra(
                BatteryManager.EXTRA_STATUS,
                BatteryManager.BATTERY_STATUS_UNKNOWN,
            ) ?: BatteryManager.BATTERY_STATUS_UNKNOWN
        return status == BatteryManager.BATTERY_STATUS_CHARGING
    }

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

    fun invalidateAutoProfile(packageName: String) {
        synchronized(autoProfileCache) {
            autoProfileCache.remove(packageName)
        }
    }

    @Suppress("DEPRECATION")
    fun getAutoProfile(context: Context, packageName: String): ThermalProfile? {
        synchronized(autoProfileCache) {
            autoProfileCache.get(packageName)?.let { cached ->
                return if (cached == AUTO_PROFILE_NONE) null else ThermalProfile.fromScenario(cached)
            }
        }
        val detected =
            when {
                packageName in CAMERA_PACKAGES -> ThermalProfile.CAMERA
                else -> {
                    val info =
                        runCatching {
                            context.packageManager.getApplicationInfo(
                                packageName,
                                PackageManager.ApplicationInfoFlags.of(0L),
                            )
                        }.getOrNull()
                    when {
                        info == null -> null
                        info.category == ApplicationInfo.CATEGORY_GAME ||
                            (info.flags and ApplicationInfo.FLAG_IS_GAME) != 0 ->
                            ThermalProfile.GAMING
                        info.category == ApplicationInfo.CATEGORY_VIDEO -> ThermalProfile.VIDEO
                        info.category == ApplicationInfo.CATEGORY_MAPS -> ThermalProfile.NAVIGATION
                        else -> null
                    }
                }
            }
        synchronized(autoProfileCache) {
            autoProfileCache.put(packageName, detected?.scenario ?: AUTO_PROFILE_NONE)
        }
        return detected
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

    private fun resolveScenario(
        context: Context,
        isCharging: Boolean,
        isScreenOn: Boolean,
        foregroundPackage: String? = null,
    ): Int {
        if (isCharging && isSmartChargingThermalEnabled(context)) {
            return if (isScreenOn) SCENARIO_CHARGE_SCREEN_ON else SCENARIO_CHARGE_SCREEN_OFF
        }
        val selected = getSelectedProfile(context)
        if (!isScreenOn) {
            return selected.scenario
        }
        if (isPerAppEnabled(context) && !foregroundPackage.isNullOrEmpty()) {
            getAppProfile(context, foregroundPackage)?.let { return it.scenario }
            if (selected != ThermalProfile.GAMING && selected != ThermalProfile.GAMING_HEAVY) {
                getAutoProfile(context, foregroundPackage)?.let { return it.scenario }
            }
        }
        return selected.scenario
    }

    fun applyEffectiveProfile(
        context: Context,
        isCharging: Boolean,
        isScreenOn: Boolean,
        foregroundPackage: String? = null,
        force: Boolean = false,
    ) {
        val target = resolveScenario(context, isCharging, isScreenOn, foregroundPackage)
        writeScenario(target, force)
    }

    private fun writeScenario(scenario: Int, force: Boolean = false): Boolean {
        val node = File(SCONFIG_NODE)
        if (!node.exists()) {
            if (DEBUG) Log.d(TAG, "$SCONFIG_NODE not present, skipping")
            return false
        }
        supportedCached = true
        val targetStr = scenario.toString()
        if (!force) {
            val current = runCatching { node.readText().trim() }.getOrNull()
            if (current == targetStr) {
                return true
            }
        }
        if (DEBUG) Log.d(TAG, "writing sconfig=$targetStr (force=$force)")
        return runCatching { node.writeText(targetStr) }
            .onFailure { e -> Log.e(TAG, "failed to write sconfig=$targetStr", e) }
            .isSuccess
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
        context.startWorker<ThermalService>()
        context.sendBroadcast(Intent(ACTION_CONFIG_CHANGED).setPackage(context.packageName))
    }
}
