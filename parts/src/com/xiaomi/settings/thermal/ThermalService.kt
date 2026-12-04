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
    private val stateLock = Any()

    private var workerThread: HandlerThread? = null
    private var workerHandler: Handler? = null
    private var displayManager: DisplayManager? = null

    private var isCharging = false
    private var isScreenOn = true
    private var perAppActive = false
    private var foregroundPackage: String? = null
    private var configReceiverRegistered = false
    private var packageReceiverRegistered = false
    private var displayListenerRegistered = false
    private var taskListenerRegistered = false
    private var batteryReceiverRegistered = false
    @Volatile private var destroyed = false

    private val bootReassertRunnable = Runnable {
        if (!destroyed) {
            syncFullState(force = true)
        }
    }

    private val taskChangeRunnable = Runnable {
        if (destroyed || !isScreenOn || !perAppActive) return@Runnable
        val nextPkg = queryForegroundPackage()
        if (nextPkg == foregroundPackage) return@Runnable
        foregroundPackage = nextPkg
        if (DEBUG) Log.d(TAG, "foregroundPackage=$foregroundPackage")
        apply(force = false)
    }

    private val taskStackListener =
        object : TaskStackListener() {
            override fun onTaskStackChanged() {
                postToWorker {
                    val handler = workerHandler ?: return@postToWorker
                    handler.removeCallbacks(taskChangeRunnable)
                    if (!destroyed) {
                        handler.postDelayed(taskChangeRunnable, TASK_CHANGE_DEBOUNCE_MS)
                    }
                }
            }
        }

    private val configReceiver =
        object : BroadcastReceiver() {
            override fun onReceive(context: Context, intent: Intent) {
                when (intent.action) {
                    ThermalController.ACTION_CONFIG_CHANGED,
                    Intent.ACTION_USER_SWITCHED -> {
                        postToWorker { syncFullState(force = true) }
                    }
                    Intent.ACTION_USER_UNLOCKED -> {
                        postToWorker { scheduleBootReassert(POST_BOOT_REASSERT_DELAY_MS) }
                    }
                }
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
                postToWorker {
                    if (charging == isCharging) return@postToWorker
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
                postToWorker {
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
                if (destroyed || displayId != Display.DEFAULT_DISPLAY) return
                val screenOn = queryScreenOn()
                if (screenOn == isScreenOn) return
                isScreenOn = screenOn
                if (!screenOn) {
                    workerHandler?.removeCallbacks(taskChangeRunnable)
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
        val thread = HandlerThread(TAG).apply { start() }
        val handler = Handler(thread.looper)
        workerThread = thread
        workerHandler = handler
        displayManager = getSystemService(DisplayManager::class.java)

        val configFilter =
            IntentFilter().apply {
                addAction(ThermalController.ACTION_CONFIG_CHANGED)
                addAction(Intent.ACTION_USER_UNLOCKED)
                addAction(Intent.ACTION_USER_SWITCHED)
            }
        runCatching {
            registerReceiver(configReceiver, configFilter, Context.RECEIVER_NOT_EXPORTED)
            configReceiverRegistered = true
        }.onFailure { e -> Log.w(TAG, "failed to register config receiver", e) }

        val pkgFilter =
            IntentFilter(Intent.ACTION_PACKAGE_FULLY_REMOVED).apply { addDataScheme("package") }
        runCatching {
            registerReceiver(packageReceiver, pkgFilter, Context.RECEIVER_NOT_EXPORTED)
            packageReceiverRegistered = true
        }.onFailure { e -> Log.w(TAG, "failed to register package receiver", e) }

        displayManager?.let { dm ->
            runCatching {
                dm.registerDisplayListener(displayListener, handler)
                displayListenerRegistered = true
            }.onFailure { e -> Log.w(TAG, "failed to register display listener", e) }
        }

        postToWorker {
            syncFullState(force = true)
            val delayMs =
                if (SystemProperties.getBoolean(PROP_BOOT_COMPLETED, false)) {
                    POST_BOOT_REASSERT_DELAY_MS
                } else {
                    BOOT_REASSERT_DELAY_MS
                }
            scheduleBootReassert(delayMs)
        }
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == ACTION_BOOT_COMPLETED_REASSERT) {
            postToWorker { scheduleBootReassert(POST_BOOT_REASSERT_DELAY_MS) }
        }
        return START_STICKY
    }

    override fun onDestroy() {
        synchronized(stateLock) { destroyed = true }
        if (configReceiverRegistered) {
            runCatching { unregisterReceiver(configReceiver) }
                .onFailure { e -> Log.w(TAG, "failed to unregister config receiver", e) }
            configReceiverRegistered = false
        }
        unregisterBatteryReceiver()
        if (packageReceiverRegistered) {
            runCatching { unregisterReceiver(packageReceiver) }
                .onFailure { e -> Log.w(TAG, "failed to unregister package receiver", e) }
            packageReceiverRegistered = false
        }
        if (displayListenerRegistered) {
            runCatching { displayManager?.unregisterDisplayListener(displayListener) }
                .onFailure { e -> Log.w(TAG, "failed to unregister display listener", e) }
            displayListenerRegistered = false
        }
        workerHandler?.removeCallbacksAndMessages(null)
        unregisterTaskStackListener()
        workerThread?.quitSafely()
        workerHandler = null
        workerThread = null
        super.onDestroy()
    }

    override fun onBind(intent: Intent?): IBinder? = null

    private fun postToWorker(action: () -> Unit): Boolean {
        if (destroyed) return false
        val thread = workerThread ?: return false
        val handler = workerHandler ?: return false
        if (!thread.isAlive) return false
        return handler.post {
            if (!destroyed) {
                action()
            }
        }
    }

    private fun scheduleBootReassert(delayMs: Long) {
        if (destroyed) return
        val handler = workerHandler ?: return
        handler.removeCallbacks(bootReassertRunnable)
        handler.postDelayed(bootReassertRunnable, delayMs)
    }

    private fun syncFullState(force: Boolean) {
        if (destroyed) return
        ThermalController.warmSupported()
        isScreenOn = queryScreenOn()
        updateBatteryReceiverRegistration()
        perAppActive = computePerAppActive()
        updateTaskStackRegistration()
        foregroundPackage = if (isScreenOn && perAppActive) queryForegroundPackage() else null
        apply(force)
        ThermalController.requestTileSync(this)
    }

    private fun computePerAppActive(): Boolean =
        ThermalController.isPerAppEnabled(this) && ThermalController.getCustomizedAppCount(this) > 0

    private fun updateBatteryReceiverRegistration() {
        synchronized(stateLock) {
            if (destroyed) return
            val enabled = ThermalController.isSmartChargingThermalEnabled(this)
            if (enabled) {
                if (!batteryReceiverRegistered) {
                    runCatching {
                        registerReceiver(
                            batteryReceiver,
                            IntentFilter(Intent.ACTION_BATTERY_CHANGED),
                            Context.RECEIVER_NOT_EXPORTED,
                        )
                        batteryReceiverRegistered = true
                    }.onFailure { e -> Log.w(TAG, "failed to register battery receiver", e) }
                }
                isCharging = ThermalController.isActivelyCharging(this)
            } else {
                unregisterBatteryReceiverLocked()
                isCharging = false
            }
        }
    }

    private fun unregisterBatteryReceiver() {
        synchronized(stateLock) { unregisterBatteryReceiverLocked() }
    }

    private fun unregisterBatteryReceiverLocked() {
        if (!batteryReceiverRegistered) return
        runCatching { unregisterReceiver(batteryReceiver) }
            .onFailure { e -> Log.w(TAG, "failed to unregister battery receiver", e) }
        batteryReceiverRegistered = false
    }

    private fun updateTaskStackRegistration() {
        synchronized(stateLock) {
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
                unregisterTaskStackListenerLocked()
            }
        }
    }

    private fun unregisterTaskStackListener() {
        synchronized(stateLock) { unregisterTaskStackListenerLocked() }
    }

    private fun unregisterTaskStackListenerLocked() {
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
        displayManager?.getDisplay(Display.DEFAULT_DISPLAY)?.state == Display.STATE_ON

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
