/*
 * SPDX-FileCopyrightText: The LineageOS Project
 * SPDX-License-Identifier: Apache-2.0
 */

package com.xiaomi.settings.touch

import android.app.Service
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.database.ContentObserver
import android.hardware.display.DisplayManager
import android.net.Uri
import android.os.Handler
import android.os.HandlerThread
import android.os.IBinder
import android.os.UserHandle
import android.provider.Settings
import android.util.Log
import android.view.Display

class TouchGestureService : Service() {
    private var workerThread: HandlerThread? = null
    private var workerHandler: Handler? = null
    private var displayManager: DisplayManager? = null
    private var settingsObserver: ContentObserver? = null

    private var observerRegistered = false
    private var receiverRegistered = false
    private var displayListenerRegistered = false
    private var lastWasOn = true
    @Volatile private var destroyed = false

    private val configReceiver =
        object : BroadcastReceiver() {
            override fun onReceive(context: Context, intent: Intent) {
                val action = intent.action ?: return
                postToWorker {
                    when (action) {
                        TouchPollingController.ACTION_POLLING_CHANGED -> {
                            TouchPollingController.apply(this@TouchGestureService)
                        }
                        TouchTuningController.ACTION_TUNING_CHANGED -> {
                            TouchTuningController.apply(this@TouchGestureService)
                        }
                        TouchTuningController.ACTION_RESET_DEFAULTS -> {
                            TouchTuningController.applyResetDefaults(this@TouchGestureService)
                        }
                        Intent.ACTION_USER_SWITCHED -> {
                            applyDoubleTapSetting()
                        }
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
                val isOn = getDisplayState() == Display.STATE_ON
                if (isOn == lastWasOn) return
                lastWasOn = isOn
                applyDoubleTapSetting()
                if (isOn) {
                    if (TouchPollingController.isEnabled(this@TouchGestureService)) {
                        TouchPollingController.apply(this@TouchGestureService)
                    }
                    if (TouchTuningController.isGameModeEnabled(this@TouchGestureService)) {
                        TouchTuningController.apply(this@TouchGestureService)
                    }
                }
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

        val observer =
            object : ContentObserver(handler) {
                override fun onChange(selfChange: Boolean, uri: Uri?) {
                    if (!destroyed) {
                        applyDoubleTapSetting()
                    }
                }
            }
        settingsObserver = observer
        runCatching {
            contentResolver.registerContentObserver(
                Settings.Secure.getUriFor(Settings.Secure.DOUBLE_TAP_TO_WAKE),
                false,
                observer,
                UserHandle.USER_ALL,
            )
            contentResolver.registerContentObserver(
                Settings.Secure.getUriFor(SETTING_DOZE_DOUBLE_TAP_GESTURE),
                false,
                observer,
                UserHandle.USER_ALL,
            )
            observerRegistered = true
        }.onFailure { e -> Log.w(TAG, "failed to register double tap observer", e) }

        val filter =
            IntentFilter().apply {
                addAction(TouchPollingController.ACTION_POLLING_CHANGED)
                addAction(TouchTuningController.ACTION_TUNING_CHANGED)
                addAction(TouchTuningController.ACTION_RESET_DEFAULTS)
                addAction(Intent.ACTION_USER_SWITCHED)
            }
        runCatching {
            registerReceiver(configReceiver, filter, Context.RECEIVER_NOT_EXPORTED)
            receiverRegistered = true
        }.onFailure { e -> Log.w(TAG, "failed to register config receiver", e) }

        displayManager?.let { dm ->
            runCatching {
                dm.registerDisplayListener(displayListener, handler)
                displayListenerRegistered = true
            }.onFailure { e -> Log.w(TAG, "failed to register display listener", e) }
        }

        postToWorker {
            lastWasOn = getDisplayState() == Display.STATE_ON
            TouchTuningController.warmModeRanges()
            applyDoubleTapSetting()
            if (TouchPollingController.isEnabled(this)) {
                TouchPollingController.apply(this)
            }
            if (TouchTuningController.isGameModeEnabled(this)) {
                TouchTuningController.apply(this)
            }
            TouchPollingController.requestTileSync(this)
        }
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        postToWorker { applyDoubleTapSetting() }
        return START_STICKY
    }

    override fun onDestroy() {
        destroyed = true
        if (observerRegistered) {
            settingsObserver?.let { observer ->
                runCatching { contentResolver.unregisterContentObserver(observer) }
                    .onFailure { e -> Log.w(TAG, "failed to unregister double tap observer", e) }
            }
            observerRegistered = false
        }
        if (receiverRegistered) {
            runCatching { unregisterReceiver(configReceiver) }
                .onFailure { e -> Log.w(TAG, "failed to unregister config receiver", e) }
            receiverRegistered = false
        }
        if (displayListenerRegistered) {
            runCatching { displayManager?.unregisterDisplayListener(displayListener) }
                .onFailure { e -> Log.w(TAG, "failed to unregister display listener", e) }
            displayListenerRegistered = false
        }
        workerHandler?.removeCallbacksAndMessages(null)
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

    private fun getDisplayState(): Int =
        displayManager?.getDisplay(Display.DEFAULT_DISPLAY)?.state ?: Display.STATE_UNKNOWN

    private fun applyDoubleTapSetting() {
        if (destroyed) return
        val dt2w =
            Settings.Secure.getIntForUser(
                contentResolver,
                Settings.Secure.DOUBLE_TAP_TO_WAKE,
                0,
                UserHandle.USER_CURRENT,
            ) != 0
        val dozeDoubleTap =
            Settings.Secure.getIntForUser(
                contentResolver,
                SETTING_DOZE_DOUBLE_TAP_GESTURE,
                0,
                UserHandle.USER_CURRENT,
            ) != 0
        val enabled = dt2w || dozeDoubleTap
        if (DEBUG) Log.d(TAG, "double tap enabled=$enabled (dt2w=$dt2w, dozeDt2p=$dozeDoubleTap)")
        TouchFeatureWrapper.setModeEnabled(TouchFeatureWrapper.MODE_TOUCH_DOUBLETAP, enabled)
    }

    companion object {
        private const val TAG = "TouchGestureService"
        private val DEBUG = Log.isLoggable(TAG, Log.DEBUG)
        private const val SETTING_DOZE_DOUBLE_TAP_GESTURE = "doze_pulse_on_double_tap"

        fun startService(context: Context) {
            context.startServiceAsUser(
                Intent(context, TouchGestureService::class.java),
                UserHandle.CURRENT,
            )
        }
    }
}
