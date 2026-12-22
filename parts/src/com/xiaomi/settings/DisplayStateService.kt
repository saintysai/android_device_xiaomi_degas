/*
 * SPDX-FileCopyrightText: The LineageOS Project
 * SPDX-License-Identifier: Apache-2.0
 */

package com.xiaomi.settings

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
import android.view.Display

abstract class DisplayStateService(private val name: String) : Service() {
    private lateinit var workerThread: HandlerThread
    private lateinit var displayManager: DisplayManager
    private lateinit var settingObserver: ContentObserver

    protected lateinit var workerHandler: Handler
        private set

    protected val displayState: Int
        get() =
            displayManager.getDisplay(Display.DEFAULT_DISPLAY)?.state ?: Display.STATE_UNKNOWN

    private val displayListener =
        object : DisplayManager.DisplayListener {
            override fun onDisplayAdded(displayId: Int) {}

            override fun onDisplayRemoved(displayId: Int) {}

            override fun onDisplayChanged(displayId: Int) {
                if (displayId == Display.DEFAULT_DISPLAY) onDisplayStateChanged()
            }
        }

    private val actionReceiver =
        object : BroadcastReceiver() {
            override fun onReceive(context: Context, intent: Intent) {
                intent.action?.let { onAction(it) }
            }
        }

    protected abstract fun onDisplayStateChanged()

    protected open fun onAction(action: String) {}

    protected open fun onSettingChanged() {}

    protected open fun onWorkerStopping() {}

    override fun onCreate() {
        super.onCreate()
        workerThread = HandlerThread(name).apply { start() }
        workerHandler = Handler(workerThread.looper)
        displayManager = getSystemService(DisplayManager::class.java)
        settingObserver =
            object : ContentObserver(workerHandler) {
                override fun onChange(selfChange: Boolean) = onSettingChanged()
            }
    }

    protected fun watchDisplayState() {
        displayManager.registerDisplayListener(
            displayListener,
            workerHandler,
            DisplayManager.EVENT_TYPE_DISPLAY_STATE,
        )
    }

    protected fun listenFor(vararg actions: String) {
        val filter = IntentFilter().apply { actions.forEach { addAction(it) } }
        registerReceiver(actionReceiver, filter, null, workerHandler, Context.RECEIVER_NOT_EXPORTED)
    }

    protected fun observe(vararg settings: Uri) {
        for (setting in settings) {
            contentResolver.registerContentObserver(
                setting,
                false,
                settingObserver,
                UserHandle.USER_ALL,
            )
        }
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int = START_STICKY

    override fun onDestroy() {
        runCatching { unregisterReceiver(actionReceiver) }
        contentResolver.unregisterContentObserver(settingObserver)
        displayManager.unregisterDisplayListener(displayListener)
        workerHandler.removeCallbacksAndMessages(null)
        workerHandler.post { onWorkerStopping() }
        workerThread.quitSafely()
        super.onDestroy()
    }

    override fun onBind(intent: Intent?): IBinder? = null
}

internal inline fun <reified T : Service> Context.startWorker(action: String? = null) {
    startServiceAsUser(Intent(this, T::class.java).setAction(action), UserHandle.CURRENT)
}
