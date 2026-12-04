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
    private lateinit var workerThread: HandlerThread
    private lateinit var workerHandler: Handler
    private lateinit var displayManager: DisplayManager
    private var lastDisplayState = Display.STATE_UNKNOWN
    @Volatile private var isDozing = false

    private val settingObserver by lazy {
        object : ContentObserver(workerHandler) {
            override fun onChange(selfChange: Boolean) {
                if (DEBUG) Log.d(TAG, "SettingObserver: onChange")
                setCurrentColorMode()
            }
        }
    }

    private val restoreRunnable = Runnable {
        if (isDozing || getDisplayState() != Display.STATE_ON) return@Runnable
        if (DEBUG) Log.d(TAG, "Restoring color mode and True Tone")
        setCurrentColorMode()
        DisplayFeatureController.applyTrueTone(this)
    }

    private val displayListener =
        object : DisplayManager.DisplayListener {
            override fun onDisplayAdded(displayId: Int) {}

            override fun onDisplayRemoved(displayId: Int) {}

            override fun onDisplayChanged(displayId: Int) {
                if (displayId != Display.DEFAULT_DISPLAY) return
                updateDisplayState()
            }
        }

    private val eventReceiver =
        object : BroadcastReceiver() {
            override fun onReceive(context: Context, intent: Intent) {
                val action = intent.action ?: return
                workerHandler.post { handleAction(action) }
            }
        }

    override fun onCreate() {
        super.onCreate()
        if (DEBUG) Log.d(TAG, "onCreate")
        workerThread = HandlerThread(TAG).apply { start() }
        workerHandler = Handler(workerThread.looper)
        displayManager = getSystemService(DisplayManager::class.java)
        contentResolver.registerContentObserver(
            Settings.System.getUriFor(Settings.System.DISPLAY_COLOR_MODE),
            false,
            settingObserver,
            UserHandle.USER_ALL,
        )
        val filter =
            IntentFilter().apply {
                addAction(DisplayFeatureController.ACTION_TRUE_TONE_CHANGED)
                addAction(Intent.ACTION_USER_SWITCHED)
            }
        registerReceiver(eventReceiver, filter, Context.RECEIVER_NOT_EXPORTED)
        displayManager.registerDisplayListener(displayListener, workerHandler)
        workerHandler.post { updateDisplayState() }
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (DEBUG) Log.d(TAG, "onStartCommand")
        return START_STICKY
    }

    override fun onDestroy() {
        if (DEBUG) Log.d(TAG, "onDestroy")
        runCatching { contentResolver.unregisterContentObserver(settingObserver) }
        runCatching { unregisterReceiver(eventReceiver) }
        runCatching { displayManager.unregisterDisplayListener(displayListener) }
        workerHandler.removeCallbacksAndMessages(null)
        workerThread.quitSafely()
        super.onDestroy()
    }

    override fun onBind(intent: Intent?): IBinder? = null

    private fun getDisplayState(): Int =
        displayManager.getDisplay(Display.DEFAULT_DISPLAY)?.state ?: Display.STATE_UNKNOWN

    private fun isDozingState(state: Int): Boolean =
        state == Display.STATE_DOZE || state == Display.STATE_DOZE_SUSPEND

    private fun updateDisplayState() {
        val state = getDisplayState()
        if (state == lastDisplayState) return
        val prevState = lastDisplayState
        lastDisplayState = state
        val nowDozing = isDozingState(state)
        if (DEBUG) Log.d(TAG, "display state $prevState -> $state (dozing=$nowDozing)")

        workerHandler.removeCallbacks(restoreRunnable)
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
                } else {
                    workerHandler.postDelayed(restoreRunnable, AOD_RESTORE_DELAY_MS)
                }
            }
            else -> {
                isDozing = false
            }
        }
    }

    private fun handleAction(action: String) {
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
        if (isDozing) {
            if (DEBUG) Log.d(TAG, "setCurrentColorMode: skip in doze")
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
        VIVID(258, 0, 2, 255),
        SATURATED(256, 1, 2, 255),
        STANDARD(257, 2, 2, 255),
        ORIGINAL(269, 26, 1, 0, true),
        P3(268, 26, 2, 0, true),
        SRGB(267, 26, 3, 0, true);

        fun setCurrent() {
            if (DEBUG) Log.d(TAG, "set current mode $this")
            DisplayFeatureWrapper.setFeature(mode, value, cookie)
            if (isExpert) {
                DisplayFeatureWrapper.setFeature(EXPERT_MODE, EXPERT_VALUE, EXPERT_COOKIE)
            }
        }

        companion object {
            private const val EXPERT_MODE = 26
            private const val EXPERT_VALUE = 0
            private const val EXPERT_COOKIE = 10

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
