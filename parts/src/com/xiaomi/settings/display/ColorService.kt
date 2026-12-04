/*
 * SPDX-FileCopyrightText: Paranoid Android
 * SPDX-License-Identifier: Apache-2.0
 */

package com.xiaomi.settings.display

import android.app.Service
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.database.ContentObserver
import android.hardware.display.DisplayManager
import android.os.Handler
import android.os.HandlerThread
import android.os.IBinder
import android.os.SystemProperties
import android.os.UserHandle
import android.provider.Settings
import android.util.Log
import android.view.Display

class ColorService : Service() {
    private var workerThread: HandlerThread? = null
    private var workerHandler: Handler? = null
    private var displayManager: DisplayManager? = null
    private var settingObserver: ContentObserver? = null

    private var observerRegistered = false
    private var receiverRegistered = false
    private var displayListenerRegistered = false

    private var lastDisplayState = Display.STATE_UNKNOWN
    @Volatile private var isDozing = false
    @Volatile private var destroyed = false

    private val restoreRunnable = Runnable {
        if (destroyed || isDozing || getDisplayState() != Display.STATE_ON) return@Runnable
        if (DEBUG) Log.d(TAG, "Restoring color mode and True Tone")
        setCurrentColorMode()
        DisplayFeatureController.applyTrueTone(this)
    }

    private val displayListener =
        object : DisplayManager.DisplayListener {
            override fun onDisplayAdded(displayId: Int) {}

            override fun onDisplayRemoved(displayId: Int) {}

            override fun onDisplayChanged(displayId: Int) {
                if (destroyed || displayId != Display.DEFAULT_DISPLAY) return
                updateDisplayState()
            }
        }

    private val eventReceiver =
        object : BroadcastReceiver() {
            override fun onReceive(context: Context, intent: Intent) {
                val action = intent.action ?: return
                postToWorker { handleAction(action) }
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
                override fun onChange(selfChange: Boolean) {
                    if (destroyed) return
                    if (DEBUG) Log.d(TAG, "SettingObserver: onChange")
                    setCurrentColorMode()
                }
            }
        settingObserver = observer
        runCatching {
            contentResolver.registerContentObserver(
                Settings.System.getUriFor(Settings.System.DISPLAY_COLOR_MODE),
                false,
                observer,
                UserHandle.USER_ALL,
            )
            observerRegistered = true
        }.onFailure { e -> Log.w(TAG, "failed to register color mode observer", e) }

        val filter =
            IntentFilter().apply {
                addAction(DisplayFeatureController.ACTION_TRUE_TONE_CHANGED)
                addAction(Intent.ACTION_USER_SWITCHED)
            }
        runCatching {
            registerReceiver(eventReceiver, filter, Context.RECEIVER_NOT_EXPORTED)
            receiverRegistered = true
        }.onFailure { e -> Log.w(TAG, "failed to register event receiver", e) }

        displayManager?.let { dm ->
            runCatching {
                dm.registerDisplayListener(displayListener, handler)
                displayListenerRegistered = true
            }.onFailure { e -> Log.w(TAG, "failed to register display listener", e) }
        }

        postToWorker { updateDisplayState() }
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (DEBUG) Log.d(TAG, "onStartCommand")
        return START_STICKY
    }

    override fun onDestroy() {
        if (DEBUG) Log.d(TAG, "onDestroy")
        destroyed = true
        if (observerRegistered) {
            settingObserver?.let { observer ->
                runCatching { contentResolver.unregisterContentObserver(observer) }
                    .onFailure { e -> Log.w(TAG, "failed to unregister color mode observer", e) }
            }
            observerRegistered = false
        }
        if (receiverRegistered) {
            runCatching { unregisterReceiver(eventReceiver) }
                .onFailure { e -> Log.w(TAG, "failed to unregister event receiver", e) }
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

    private fun isDozingState(state: Int): Boolean =
        state == Display.STATE_DOZE || state == Display.STATE_DOZE_SUSPEND

    private fun updateDisplayState() {
        if (destroyed) return
        val state = getDisplayState()
        if (state == lastDisplayState) return
        val prevState = lastDisplayState
        lastDisplayState = state
        val nowDozing = isDozingState(state)
        if (DEBUG) Log.d(TAG, "display state $prevState -> $state (dozing=$nowDozing)")

        workerHandler?.removeCallbacks(restoreRunnable)
        when {
            nowDozing -> {
                if (!isDozing) {
                    isDozing = true
                    if (DEBUG) Log.d(TAG, "Entered doze, setting color mode to STANDARD")
                    ColorMode.STANDARD.setCurrent()
                }
            }
            state == Display.STATE_ON -> {
                isDozing = false
                if (prevState == Display.STATE_UNKNOWN) {
                    setCurrentColorMode()
                    DisplayFeatureController.applyTrueTone(this)
                } else if (!destroyed) {
                    workerHandler?.postDelayed(restoreRunnable, AOD_RESTORE_DELAY_MS)
                }
            }
            else -> {
                isDozing = false
            }
        }
    }

    private fun handleAction(action: String) {
        if (destroyed) return
        if (DEBUG) Log.d(TAG, "handleAction: $action")
        when (action) {
            DisplayFeatureController.ACTION_TRUE_TONE_CHANGED -> {
                if (!isDozing && getDisplayState() == Display.STATE_ON) {
                    DisplayFeatureController.applyTrueTone(this)
                }
            }
            Intent.ACTION_USER_SWITCHED -> {
                if (!isDozing && getDisplayState() == Display.STATE_ON) {
                    setCurrentColorMode()
                    DisplayFeatureController.applyTrueTone(this)
                }
            }
        }
    }

    private fun setCurrentColorMode() {
        if (destroyed || isDozing) {
            if (DEBUG) Log.d(TAG, "setCurrentColorMode: skip in doze/destroyed")
            return
        }
        val colorMode =
            Settings.System.getIntForUser(
                contentResolver,
                Settings.System.DISPLAY_COLOR_MODE,
                DEFAULT_COLOR_MODE,
                UserHandle.USER_CURRENT,
            )
        val mode =
            ColorMode.fromId(colorMode)
                ?: run {
                    Log.e(TAG, "setCurrentColorMode: $colorMode is not in colorMap!")
                    return
                }
        if (DEBUG) Log.d(TAG, "setCurrentColorMode: $mode")
        mode.setCurrent()
    }

    enum class ColorMode(
        val id: Int,
        val mode: Int,
        val value: Int,
        val cookie: Int,
        val isExpert: Boolean = false,
    ) {
        VIVID(
            258,
            DisplayFeatureWrapper.MODE_COLOR_VIVID,
            DisplayFeatureWrapper.VALUE_COLOR_DEFAULT,
            DisplayFeatureWrapper.COOKIE_DEFAULT,
        ),
        SATURATED(
            256,
            DisplayFeatureWrapper.MODE_COLOR_SATURATED,
            DisplayFeatureWrapper.VALUE_COLOR_DEFAULT,
            DisplayFeatureWrapper.COOKIE_DEFAULT,
        ),
        STANDARD(
            257,
            DisplayFeatureWrapper.MODE_COLOR_STANDARD,
            DisplayFeatureWrapper.VALUE_COLOR_DEFAULT,
            DisplayFeatureWrapper.COOKIE_DEFAULT,
        ),
        ORIGINAL(
            269,
            DisplayFeatureWrapper.MODE_COLOR_EXPERT,
            DisplayFeatureWrapper.VALUE_EXPERT_ORIGINAL,
            DisplayFeatureWrapper.COOKIE_NONE,
            true,
        ),
        P3(
            268,
            DisplayFeatureWrapper.MODE_COLOR_EXPERT,
            DisplayFeatureWrapper.VALUE_EXPERT_P3,
            DisplayFeatureWrapper.COOKIE_NONE,
            true,
        ),
        SRGB(
            267,
            DisplayFeatureWrapper.MODE_COLOR_EXPERT,
            DisplayFeatureWrapper.VALUE_EXPERT_SRGB,
            DisplayFeatureWrapper.COOKIE_NONE,
            true,
        );

        fun setCurrent(): Boolean {
            if (DEBUG) Log.d(TAG, "set current mode $this")
            var applied = DisplayFeatureWrapper.setFeature(mode, value, cookie)
            if (applied && isExpert) {
                applied =
                    DisplayFeatureWrapper.setFeature(
                        DisplayFeatureWrapper.MODE_COLOR_EXPERT,
                        DisplayFeatureWrapper.VALUE_EXPERT_APPLY,
                        DisplayFeatureWrapper.COOKIE_EXPERT_APPLY,
                    )
            }
            return applied
        }

        companion object {
            fun fromId(id: Int): ColorMode? = entries.find { it.id == id }
        }
    }

    companion object {
        private const val TAG = "ColorService"
        private val DEBUG = Log.isLoggable(TAG, Log.DEBUG)
        private const val AOD_RESTORE_DELAY_MS = 100L

        private val DEFAULT_COLOR_MODE =
            SystemProperties.getInt("persist.sys.sf.native_mode", ColorMode.STANDARD.id)

        fun startService(context: Context) {
            context.startServiceAsUser(
                Intent(context, ColorService::class.java),
                UserHandle.CURRENT,
            )
        }
    }
}
