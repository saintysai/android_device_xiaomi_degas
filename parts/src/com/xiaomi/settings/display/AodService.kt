/*
 * SPDX-FileCopyrightText: The LineageOS Project
 * SPDX-License-Identifier: Apache-2.0
 */

package com.xiaomi.settings.display

import android.app.Service
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.content.res.Resources
import android.database.ContentObserver
import android.hardware.Sensor
import android.hardware.SensorEvent
import android.hardware.SensorEventListener
import android.hardware.SensorManager
import android.hardware.biometrics.BiometricManager
import android.hardware.display.DisplayManager
import android.net.Uri
import android.os.Handler
import android.os.HandlerThread
import android.os.IBinder
import android.os.UserHandle
import android.provider.Settings
import android.util.Log
import android.view.Display
import com.xiaomi.settings.display.AodBrightnessController.Mode
import com.xiaomi.settings.touch.TouchFeatureWrapper

class AodService : Service() {
    private val sensorLock = Any()

    private var workerThread: HandlerThread? = null
    private var workerHandler: Handler? = null
    private var displayManager: DisplayManager? = null
    private var sensorManager: SensorManager? = null
    private var lightSensor: Sensor? = null
    private var screenOffUdfpsObserver: ContentObserver? = null

    private var configReceiverRegistered = false
    private var udfpsObserverRegistered = false
    private var displayListenerRegistered = false

    private var lastDisplayState = Display.STATE_UNKNOWN
    private var wasDozing = false
    @Volatile private var fodArmed = false
    private var brightAmbient = false
    private var appliedBrightness: Int? = null
    private var lightListenerRegistered = false
    @Volatile private var destroyed = false

    private val applyBrightnessRunnable = Runnable {
        if (!destroyed) {
            applyDozeBrightness()
        }
    }

    private val stepHbmRunnable = Runnable {
        if (!destroyed && wasDozing && isDozingState(getDisplayState()) && targetIsHbm()) {
            write(AodBrightnessController.DOZE_BRIGHTNESS_HBM)
        }
    }

    private val lightSensorListener =
        object : SensorEventListener {
            override fun onSensorChanged(event: SensorEvent) {
                if (destroyed || !wasDozing || event.values.isEmpty()) return
                if (AodBrightnessController.getMode(this@AodService) != Mode.AUTO) return
                val lux = event.values[0]
                if (!lux.isFinite() || lux < 0f) return
                val next =
                    if (brightAmbient) lux > DIM_AMBIENT_LUX else lux >= BRIGHT_AMBIENT_LUX
                if (next == brightAmbient) return
                brightAmbient = next
                if (DEBUG) Log.d(TAG, "auto AOD lux=$lux brightAmbient=$brightAmbient")
                workerHandler?.let { handler ->
                    handler.removeCallbacks(applyBrightnessRunnable)
                    handler.removeCallbacks(stepHbmRunnable)
                    if (!destroyed) {
                        handler.postDelayed(applyBrightnessRunnable, AMBIENT_DEBOUNCE_MS)
                    }
                }
            }

            override fun onAccuracyChanged(sensor: Sensor?, accuracy: Int) {}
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

    private val configReceiver =
        object : BroadcastReceiver() {
            override fun onReceive(context: Context, intent: Intent) {
                val action = intent.action ?: return
                postToWorker {
                    when (action) {
                        AodBrightnessController.ACTION_AOD_CONFIG_CHANGED -> {
                            onAodModeChanged()
                        }
                        Intent.ACTION_USER_SWITCHED -> {
                            updateFodState(getDisplayState())
                        }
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
        sensorManager = getSystemService(SensorManager::class.java)
        lightSensor =
            sensorManager
                ?.getSensorList(Sensor.TYPE_LIGHT)
                ?.firstOrNull { !it.isWakeUpSensor }
                ?: sensorManager?.getDefaultSensor(Sensor.TYPE_LIGHT)

        val filter =
            IntentFilter().apply {
                addAction(AodBrightnessController.ACTION_AOD_CONFIG_CHANGED)
                addAction(Intent.ACTION_USER_SWITCHED)
            }
        runCatching {
            registerReceiver(configReceiver, filter, Context.RECEIVER_NOT_EXPORTED)
            configReceiverRegistered = true
        }.onFailure { e -> Log.w(TAG, "failed to register config receiver", e) }

        val observer =
            object : ContentObserver(handler) {
                override fun onChange(selfChange: Boolean, uri: Uri?) {
                    if (!destroyed) {
                        updateFodState(getDisplayState())
                    }
                }
            }
        screenOffUdfpsObserver = observer
        runCatching {
            contentResolver.registerContentObserver(
                Settings.Secure.getUriFor(SETTING_SCREEN_OFF_UDFPS_ENABLED),
                false,
                observer,
                UserHandle.USER_ALL,
            )
            udfpsObserverRegistered = true
        }.onFailure { e -> Log.w(TAG, "failed to register UDFPS observer", e) }

        displayManager?.let { dm ->
            runCatching {
                dm.registerDisplayListener(displayListener, handler)
                displayListenerRegistered = true
            }.onFailure { e -> Log.w(TAG, "failed to register display listener", e) }
        }

        postToWorker { updateDisplayState() }
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        postToWorker { updateFodState(getDisplayState()) }
        return START_STICKY
    }

    override fun onDestroy() {
        synchronized(sensorLock) { destroyed = true }
        if (configReceiverRegistered) {
            runCatching { unregisterReceiver(configReceiver) }
                .onFailure { e -> Log.w(TAG, "failed to unregister config receiver", e) }
            configReceiverRegistered = false
        }
        if (udfpsObserverRegistered) {
            screenOffUdfpsObserver?.let { observer ->
                runCatching { contentResolver.unregisterContentObserver(observer) }
                    .onFailure { e -> Log.w(TAG, "failed to unregister UDFPS observer", e) }
            }
            udfpsObserverRegistered = false
        }
        if (displayListenerRegistered) {
            runCatching { displayManager?.unregisterDisplayListener(displayListener) }
                .onFailure { e -> Log.w(TAG, "failed to unregister display listener", e) }
            displayListenerRegistered = false
        }
        stopLightSensor()
        val handler = workerHandler
        val thread = workerThread
        handler?.removeCallbacksAndMessages(null)
        val disarmPosted =
            if (handler != null && thread != null && thread.isAlive) {
                handler.post { disarmFodIfNeeded() }
            } else {
                false
            }
        if (!disarmPosted) {
            disarmFodIfNeeded()
        }
        thread?.quitSafely()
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

    private fun disarmFodIfNeeded() {
        if (fodArmed) {
            setFodDetectionEnabled(false)
            fodArmed = false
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
        lastDisplayState = state
        val isDozing = isDozingState(state)
        if (DEBUG) Log.d(TAG, "display state=$state dozing=$isDozing")

        workerHandler?.removeCallbacks(applyBrightnessRunnable)
        workerHandler?.removeCallbacks(stepHbmRunnable)
        appliedBrightness = null

        updateFodState(state)

        if (isDozing != wasDozing) {
            wasDozing = isDozing
            if (isDozing) {
                brightAmbient = false
                if (AodBrightnessController.getMode(this) == Mode.AUTO) {
                    startLightSensor()
                }
            } else {
                stopLightSensor()
            }
        }

        if (isDozing && !destroyed) {
            workerHandler?.postDelayed(applyBrightnessRunnable, ENTER_DELAY_MS)
        }
    }

    private fun onAodModeChanged() {
        if (destroyed || !wasDozing) return
        workerHandler?.removeCallbacks(applyBrightnessRunnable)
        workerHandler?.removeCallbacks(stepHbmRunnable)
        appliedBrightness = null
        if (AodBrightnessController.getMode(this) == Mode.AUTO) {
            brightAmbient = false
            startLightSensor()
        } else {
            stopLightSensor()
        }
        applyDozeBrightness()
    }

    private fun updateFodState(state: Int) {
        if (destroyed) return
        val shouldArm = shouldArmFod(state)
        if (shouldArm == fodArmed) return
        fodArmed = shouldArm
        if (DEBUG) Log.d(TAG, "updateFodState state=$state fodArmed=$fodArmed")
        setFodDetectionEnabled(shouldArm)
    }

    private fun shouldArmFod(state: Int): Boolean =
        when {
            isDozingState(state) -> true
            state == Display.STATE_OFF -> isScreenOffUdfpsEnabled()
            else -> false
        }

    private fun isScreenOffUdfpsEnabled(): Boolean {
        val supported =
            readSystemBool("config_screen_off_udfps_enabled", defaultValue = false) ||
                readSystemBool("config_supportScreenOffUdfps", defaultValue = false)
        if (!supported) return false

        val defaultOn =
            readSystemBool("config_screen_off_udfps_default_on", defaultValue = false)
        val settingEnabled =
            Settings.Secure.getIntForUser(
                contentResolver,
                SETTING_SCREEN_OFF_UDFPS_ENABLED,
                if (defaultOn) 1 else 0,
                UserHandle.USER_CURRENT,
            ) != 0
        if (!settingEnabled) return false

        val biometricStatus =
            runCatching {
                getSystemService(BiometricManager::class.java)
                    ?.canAuthenticate(BiometricManager.Authenticators.BIOMETRIC_STRONG)
            }.getOrNull()
        return biometricStatus != BiometricManager.BIOMETRIC_ERROR_NONE_ENROLLED
    }

    private fun readSystemBool(name: String, defaultValue: Boolean): Boolean =
        runCatching {
            val sysRes = Resources.getSystem()
            val resId = sysRes.getIdentifier(name, "bool", "android")
            if (resId != 0) sysRes.getBoolean(resId) else defaultValue
        }.getOrDefault(defaultValue)

    private fun setFodDetectionEnabled(enabled: Boolean) {
        TouchFeatureWrapper.setModeValue(
            TouchFeatureWrapper.TOUCH_ID_PRIMARY,
            TouchFeatureWrapper.MODE_TOUCH_FOD_ENABLE,
            if (enabled) 1 else 0,
        )
    }

    private fun targetIsHbm(): Boolean =
        when (AodBrightnessController.getMode(this)) {
            Mode.HIGH -> true
            Mode.LOW -> false
            Mode.AUTO -> brightAmbient
        }

    private fun applyDozeBrightness() {
        workerHandler?.removeCallbacks(stepHbmRunnable)
        if (destroyed || !wasDozing || !isDozingState(getDisplayState())) return
        val target =
            if (targetIsHbm()) {
                AodBrightnessController.DOZE_BRIGHTNESS_HBM
            } else {
                AodBrightnessController.DOZE_BRIGHTNESS_LBM
            }
        if (appliedBrightness == target) return
        write(AodBrightnessController.DOZE_BRIGHTNESS_LBM)
        if (target == AodBrightnessController.DOZE_BRIGHTNESS_HBM && !destroyed) {
            workerHandler?.postDelayed(stepHbmRunnable, STEP_DELAY_MS)
        }
    }

    private fun startLightSensor() {
        synchronized(sensorLock) {
            if (destroyed || lightListenerRegistered) return
            val sm = sensorManager ?: return
            val sensor = lightSensor ?: return
            val handler = workerHandler ?: return
            val thread = workerThread ?: return
            if (!thread.isAlive) return
            lightListenerRegistered =
                runCatching {
                    sm.registerListener(
                        lightSensorListener,
                        sensor,
                        SensorManager.SENSOR_DELAY_NORMAL,
                        handler,
                    )
                }
                    .onFailure { e -> Log.w(TAG, "failed to register light sensor listener", e) }
                    .getOrDefault(false)
        }
    }

    private fun stopLightSensor() {
        synchronized(sensorLock) {
            if (!lightListenerRegistered) return
            try {
                sensorManager?.unregisterListener(lightSensorListener)
            } catch (e: RuntimeException) {
                Log.w(TAG, "failed to unregister light sensor listener", e)
            } finally {
                lightListenerRegistered = false
            }
        }
    }

    private fun write(value: Int) {
        if (AodBrightnessController.writeDozeBrightness(value)) {
            appliedBrightness = value
        }
    }

    companion object {
        private const val TAG = "AodService"
        private val DEBUG = Log.isLoggable(TAG, Log.DEBUG)

        private const val SETTING_SCREEN_OFF_UDFPS_ENABLED = "screen_off_udfps_enabled"

        private const val ENTER_DELAY_MS = 250L
        private const val STEP_DELAY_MS = 50L
        private const val AMBIENT_DEBOUNCE_MS = 1_000L
        private const val BRIGHT_AMBIENT_LUX = 1_500f
        private const val DIM_AMBIENT_LUX = 1_000f

        fun startService(context: Context) {
            context.startServiceAsUser(Intent(context, AodService::class.java), UserHandle.CURRENT)
        }
    }
}
