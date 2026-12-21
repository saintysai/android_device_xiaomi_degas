/*
 * SPDX-FileCopyrightText: The LineageOS Project
 * SPDX-License-Identifier: Apache-2.0
 */

package com.xiaomi.settings.thermal

import android.app.ActivityTaskManager
import android.app.Service
import android.app.TaskStackListener
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.hardware.display.DisplayManager
import android.os.BatteryManager
import android.os.Handler
import android.os.HandlerThread
import android.os.IBinder
import android.os.RemoteException
import android.os.SystemProperties
import android.os.UserHandle
import android.util.Log
import android.view.Display

class ThermalService : Service() {
    private lateinit var workerThread: HandlerThread
    private lateinit var workerHandler: Handler
    private lateinit var displayManager: DisplayManager

    private var isCharging = false
    private var isScreenOn = true
    private var perAppActive = false
    private var foregroundPackage: String? = null
    private var taskListenerRegistered = false
    private var batteryReceiverRegistered = false
    @Volatile private var destroyed = false

    private val bootReassertRunnable = Runnable { apply(force = true) }

    private val taskChangeRunnable = Runnable {
        if (!isScreenOn || !perAppActive) return@Runnable
        val nextPkg = queryForegroundPackage()
        if (nextPkg == foregroundPackage) return@Runnable
        foregroundPackage = nextPkg
        if (DEBUG) Log.d(TAG, "foregroundPackage=$foregroundPackage")
        apply(force = false)
    }

    private val taskStackListener =
        object : TaskStackListener() {
            override fun onTaskStackChanged() {
                workerHandler.removeCallbacks(taskChangeRunnable)
                workerHandler.postDelayed(taskChangeRunnable, TASK_CHANGE_DEBOUNCE_MS)
            }
        }

    private val configReceiver =
        object : BroadcastReceiver() {
            override fun onReceive(context: Context, intent: Intent) {
                if (intent.action != ThermalController.ACTION_CONFIG_CHANGED) return
                workerHandler.post { handleConfigChanged() }
            }
        }

    private val batteryReceiver =
        object : BroadcastReceiver() {
            override fun onReceive(context: Context, intent: Intent) {
                if (intent.action != Intent.ACTION_BATTERY_CHANGED) return
                val status =
                    intent.getIntExtra(
                        BatteryManager.EXTRA_STATUS,
                        BatteryManager.BATTERY_STATUS_UNKNOWN,
                    )
                val charging = status == BatteryManager.BATTERY_STATUS_CHARGING
                workerHandler.post {
                    if (charging == isCharging) return@post
                    isCharging = charging
                    if (DEBUG) Log.d(TAG, "activelyCharging=$isCharging")
                    apply(force = false)
                    ThermalController.requestTileSync(this@ThermalService)
                }
            }
        }

    private val packageReceiver =
        object : BroadcastReceiver() {
            override fun onReceive(context: Context, intent: Intent) {
                if (intent.action != Intent.ACTION_PACKAGE_FULLY_REMOVED) return
                val pkg = intent.data?.schemeSpecificPart ?: return
                workerHandler.post {
                    ThermalController.invalidateAutoProfile(pkg)
                    if (ThermalController.getAppProfile(this@ThermalService, pkg) != null) {
                        ThermalController.setAppProfile(this@ThermalService, pkg, null)
                    }
                }
            }
        }

    private val displayListener =
        object : DisplayManager.DisplayListener {
            override fun onDisplayAdded(displayId: Int) {}

            override fun onDisplayRemoved(displayId: Int) {}

            override fun onDisplayChanged(displayId: Int) {
                if (displayId != Display.DEFAULT_DISPLAY) return
                val screenOn = queryScreenOn()
                if (screenOn == isScreenOn) return
                isScreenOn = screenOn
                if (!screenOn) {
                    workerHandler.removeCallbacks(taskChangeRunnable)
                    foregroundPackage = null
                } else if (perAppActive) {
                    foregroundPackage = queryForegroundPackage()
                }
                apply(force = false)
            }
        }

    override fun onCreate() {
        super.onCreate()
        if (DEBUG) Log.d(TAG, "onCreate")
        workerThread = HandlerThread(TAG).apply { start() }
        workerHandler = Handler(workerThread.looper)
        displayManager = getSystemService(DisplayManager::class.java)

        registerReceiver(
            configReceiver,
            IntentFilter(ThermalController.ACTION_CONFIG_CHANGED),
            Context.RECEIVER_NOT_EXPORTED,
        )
        val pkgFilter =
            IntentFilter(Intent.ACTION_PACKAGE_FULLY_REMOVED).apply { addDataScheme("package") }
        registerReceiver(packageReceiver, pkgFilter, Context.RECEIVER_NOT_EXPORTED)
        displayManager.registerDisplayListener(displayListener, workerHandler)

        workerHandler.post {
            ThermalController.warmSupported()
            isScreenOn = queryScreenOn()
            updateBatteryReceiverRegistration()
            perAppActive = computePerAppActive()
            updateTaskStackRegistration()
            if (isScreenOn && perAppActive) {
                foregroundPackage = queryForegroundPackage()
            }
            apply(force = true)
            ThermalController.requestTileSync(this)

            val delayMs =
                if (SystemProperties.getBoolean(PROP_BOOT_COMPLETED, false)) {
                    POST_BOOT_REASSERT_DELAY_MS
                } else {
                    BOOT_REASSERT_DELAY_MS
                }
            workerHandler.removeCallbacks(bootReassertRunnable)
            workerHandler.postDelayed(bootReassertRunnable, delayMs)
        }
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == ACTION_BOOT_COMPLETED_REASSERT) {
            workerHandler.removeCallbacks(bootReassertRunnable)
            workerHandler.postDelayed(bootReassertRunnable, POST_BOOT_REASSERT_DELAY_MS)
        }
        return START_STICKY
    }

    override fun onDestroy() {
        synchronized(this) { destroyed = true }
        runCatching { unregisterReceiver(configReceiver) }
        unregisterBatteryReceiver()
        runCatching { unregisterReceiver(packageReceiver) }
        runCatching { displayManager.unregisterDisplayListener(displayListener) }
        workerHandler.removeCallbacksAndMessages(null)
        unregisterTaskStackListener()
        workerThread.quitSafely()
        super.onDestroy()
    }

    override fun onBind(intent: Intent?): IBinder? = null

    private fun handleConfigChanged() {
        updateBatteryReceiverRegistration()
        perAppActive = computePerAppActive()
        updateTaskStackRegistration()
        foregroundPackage = if (isScreenOn && perAppActive) queryForegroundPackage() else null
        apply(force = true)
        ThermalController.requestTileSync(this)
    }

    private fun computePerAppActive(): Boolean =
        ThermalController.isPerAppEnabled(this)

    @Synchronized
    private fun updateBatteryReceiverRegistration() {
        if (destroyed) return
        val enabled = ThermalController.isSmartChargingThermalEnabled(this)
        if (enabled) {
            if (!batteryReceiverRegistered) {
                registerReceiver(
                    batteryReceiver,
                    IntentFilter(Intent.ACTION_BATTERY_CHANGED),
                    Context.RECEIVER_NOT_EXPORTED,
                )
                batteryReceiverRegistered = true
            }
            isCharging = ThermalController.isActivelyCharging(this)
        } else {
            unregisterBatteryReceiver()
            isCharging = false
        }
    }

    @Synchronized
    private fun unregisterBatteryReceiver() {
        if (!batteryReceiverRegistered) return
        runCatching { unregisterReceiver(batteryReceiver) }
        batteryReceiverRegistered = false
    }

    @Synchronized
    private fun updateTaskStackRegistration() {
        if (destroyed) return
        if (perAppActive && !taskListenerRegistered) {
            try {
                ActivityTaskManager.getService().registerTaskStackListener(taskStackListener)
                taskListenerRegistered = true
                if (DEBUG) Log.d(TAG, "registered TaskStackListener")
            } catch (e: RemoteException) {
                Log.e(TAG, "failed to register TaskStackListener", e)
            }
        } else if (!perAppActive && taskListenerRegistered) {
            unregisterTaskStackListener()
        }
    }

    @Synchronized
    private fun unregisterTaskStackListener() {
        if (!taskListenerRegistered) return
        try {
            ActivityTaskManager.getService().unregisterTaskStackListener(taskStackListener)
        } catch (e: RemoteException) {
            Log.w(TAG, "failed to unregister TaskStackListener", e)
        } finally {
            taskListenerRegistered = false
        }
    }

    private fun queryForegroundPackage(): String? =
        runCatching { ActivityTaskManager.getService().focusedRootTaskInfo?.topActivity?.packageName }
            .onFailure { e -> if (DEBUG) Log.d(TAG, "queryForegroundPackage failed", e) }
            .getOrNull()

    private fun queryScreenOn(): Boolean =
        displayManager.getDisplay(Display.DEFAULT_DISPLAY)?.state == Display.STATE_ON

    private fun apply(force: Boolean) {
        ThermalController.applyEffectiveProfile(
            this,
            isCharging,
            isScreenOn,
            foregroundPackage,
            force,
        )
    }

    companion object {
        private const val TAG = "ThermalService"
        private val DEBUG = Log.isLoggable(TAG, Log.DEBUG)
        private const val PROP_BOOT_COMPLETED = "sys.boot_completed"
        private const val ACTION_BOOT_COMPLETED_REASSERT =
            "com.xiaomi.settings.thermal.BOOT_COMPLETED_REASSERT"
        private const val BOOT_REASSERT_DELAY_MS = 10_000L
        private const val POST_BOOT_REASSERT_DELAY_MS = 1_000L
        private const val TASK_CHANGE_DEBOUNCE_MS = 100L

        fun startService(context: Context) {
            context.startServiceAsUser(
                Intent(context, ThermalService::class.java),
                UserHandle.CURRENT,
            )
        }

        fun onBootCompleted(context: Context) {
            context.startServiceAsUser(
                Intent(context, ThermalService::class.java)
                    .setAction(ACTION_BOOT_COMPLETED_REASSERT),
                UserHandle.CURRENT,
            )
        }
    }
}
