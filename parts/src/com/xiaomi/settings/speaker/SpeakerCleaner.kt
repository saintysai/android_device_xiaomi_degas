/*
 * SPDX-FileCopyrightText: The LineageOS Project
 * SPDX-License-Identifier: Apache-2.0
 */

package com.xiaomi.settings.speaker

import android.content.Context
import android.media.AudioAttributes
import android.media.AudioDeviceCallback
import android.media.AudioDeviceInfo
import android.media.AudioFocusRequest
import android.media.AudioFormat
import android.media.AudioManager
import android.media.AudioTrack
import android.os.Handler
import android.os.Looper
import android.util.Log
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicLong
import kotlin.math.PI
import kotlin.math.round
import kotlin.math.sin

class SpeakerCleaner(context: Context) {
    enum class StartResult {
        STARTED,
        ALREADY_RUNNING,
        BLOCKED_BY_HEADSET,
    }

    private val appContext = context.applicationContext
    private val mainHandler = Handler(Looper.getMainLooper())
    private val running = AtomicBoolean(false)
    private val cancelRequested = AtomicBoolean(false)
    private val sessionId = AtomicLong(0L)

    private val trackLock = Any()
    private var activeTrack: AudioTrack? = null

    private val restoreLock = Any()
    private var pendingRestoreCallback: AudioDeviceCallback? = null
    private var pendingRestoreVolume: Int = -1

    @Volatile private var workerThread: Thread? = null

    val isRunning: Boolean
        get() = running.get()

    fun start(
        onTick: (remainingSeconds: Int) -> Unit,
        onComplete: () -> Unit,
    ): StartResult {
        val audioManager = appContext.getSystemService(AudioManager::class.java)
        if (audioManager != null && hasExternalHeadset(audioManager)) {
            return StartResult.BLOCKED_BY_HEADSET
        }
        if (!running.compareAndSet(false, true)) return StartResult.ALREADY_RUNNING
        cancelRequested.set(false)
        val sid = sessionId.incrementAndGet()

        val deferredPrevVolume =
            if (audioManager != null) cancelPendingRestore(audioManager) else -1

        val thread =
            Thread(
                {
                    val builtinSpeaker =
                        audioManager
                            ?.getDevices(AudioManager.GET_DEVICES_OUTPUTS)
                            ?.firstOrNull { it.type == AudioDeviceInfo.TYPE_BUILTIN_SPEAKER }
                    val attributes =
                        AudioAttributes.Builder()
                            .setUsage(AudioAttributes.USAGE_MEDIA)
                            .setContentType(AudioAttributes.CONTENT_TYPE_SONIFICATION)
                            .build()
                    val focusRequest =
                        AudioFocusRequest.Builder(AudioManager.AUDIOFOCUS_GAIN_TRANSIENT)
                            .setAudioAttributes(attributes)
                            .setOnAudioFocusChangeListener(
                                { focusChange ->
                                    when (focusChange) {
                                        AudioManager.AUDIOFOCUS_LOSS,
                                        AudioManager.AUDIOFOCUS_LOSS_TRANSIENT,
                                        AudioManager.AUDIOFOCUS_LOSS_TRANSIENT_CAN_DUCK -> {
                                            Log.i(
                                                TAG,
                                                "Audio focus lost ($focusChange); stopping speaker cleaner",
                                            )
                                            stop()
                                        }
                                    }
                                },
                                mainHandler,
                            )
                            .build()

                    var previousVolume = -1
                    var volumeRaised = false
                    var focusGranted = false
                    var deviceCallbackRegistered = false
                    var localTrack: AudioTrack? = null

                    val deviceCallback =
                        object : AudioDeviceCallback() {
                            override fun onAudioDevicesAdded(
                                addedDevices: Array<out AudioDeviceInfo>
                            ) {
                                if (
                                    addedDevices.any {
                                        it.isSink && it.type in EXTERNAL_HEADSET_TYPES
                                    }
                                ) {
                                    Log.i(
                                        TAG,
                                        "External audio device connected; stopping speaker cleaner",
                                    )
                                    stop()
                                }
                            }
                        }

                    try {
                        if (audioManager != null) {
                            runCatching {
                                audioManager.registerAudioDeviceCallback(deviceCallback, mainHandler)
                                deviceCallbackRegistered = true
                            }.onFailure { e ->
                                Log.w(TAG, "Failed to register audio device callback", e)
                            }

                            if (cancelRequested.get() || hasExternalHeadset(audioManager)) {
                                return@Thread
                            }

                            val focusResult =
                                runCatching { audioManager.requestAudioFocus(focusRequest) }
                                    .onFailure { e -> Log.w(TAG, "Audio focus request failed", e) }
                                    .getOrDefault(AudioManager.AUDIOFOCUS_REQUEST_FAILED)
                            focusGranted = focusResult == AudioManager.AUDIOFOCUS_REQUEST_GRANTED
                            if (!focusGranted) {
                                Log.w(TAG, "Audio focus denied ($focusResult); aborting cleaner")
                                return@Thread
                            }
                            if (cancelRequested.get() || hasExternalHeadset(audioManager)) {
                                return@Thread
                            }

                            previousVolume =
                                if (deferredPrevVolume >= 0) {
                                    deferredPrevVolume
                                } else {
                                    audioManager.getStreamVolume(AudioManager.STREAM_MUSIC)
                                }
                            val maxVol = audioManager.getStreamMaxVolume(AudioManager.STREAM_MUSIC)
                            runCatching {
                                audioManager.setStreamVolume(AudioManager.STREAM_MUSIC, maxVol, 0)
                                volumeRaised = true
                            }.onFailure { e -> Log.w(TAG, "Failed to raise speaker volume", e) }
                        }

                        val chunkPcm = buildToneChunk()
                        val minBuf =
                            AudioTrack.getMinBufferSize(
                                SAMPLE_RATE,
                                AudioFormat.CHANNEL_OUT_MONO,
                                AudioFormat.ENCODING_PCM_16BIT,
                            )
                        if (minBuf <= 0) {
                            Log.e(TAG, "Invalid AudioTrack min buffer size: $minBuf")
                            return@Thread
                        }
                        val bufferBytes = maxOf(minBuf, chunkPcm.size * 2)

                        val builtTrack =
                            AudioTrack.Builder()
                                .setAudioAttributes(attributes)
                                .setAudioFormat(
                                    AudioFormat.Builder()
                                        .setSampleRate(SAMPLE_RATE)
                                        .setEncoding(AudioFormat.ENCODING_PCM_16BIT)
                                        .setChannelMask(AudioFormat.CHANNEL_OUT_MONO)
                                        .build()
                                )
                                .setBufferSizeInBytes(bufferBytes)
                                .setTransferMode(AudioTrack.MODE_STREAM)
                                .build()
                        localTrack = builtTrack

                        if (builtTrack.state != AudioTrack.STATE_INITIALIZED) {
                            Log.e(TAG, "AudioTrack failed to initialize (state=${builtTrack.state})")
                            return@Thread
                        }
                        if (builtinSpeaker != null) {
                            builtTrack.setPreferredDevice(builtinSpeaker)
                        }

                        synchronized(trackLock) {
                            if (cancelRequested.get()) return@Thread
                            activeTrack = builtTrack
                        }

                        if (audioManager != null && hasExternalHeadset(audioManager)) {
                            return@Thread
                        }

                        builtTrack.play()

                        for (sec in DURATION_SECONDS downTo 1) {
                            if (cancelRequested.get()) break
                            mainHandler.post {
                                if (sessionId.get() == sid && running.get()) {
                                    onTick(sec)
                                }
                            }
                            for (chunk in 0 until CHUNKS_PER_SECOND) {
                                if (cancelRequested.get()) break
                                val written =
                                    builtTrack.write(
                                        chunkPcm,
                                        0,
                                        chunkPcm.size,
                                        AudioTrack.WRITE_BLOCKING,
                                    )
                                if (written < 0) {
                                    if (!cancelRequested.get()) {
                                        Log.e(TAG, "AudioTrack write error: $written")
                                    }
                                    cancelRequested.set(true)
                                    break
                                }
                            }
                        }
                    } catch (e: Exception) {
                        if (!cancelRequested.get()) {
                            Log.e(TAG, "Speaker cleaning failed", e)
                        }
                    } finally {
                        synchronized(trackLock) {
                            val trackToRelease = activeTrack ?: localTrack
                            activeTrack = null
                            localTrack = null
                            if (trackToRelease != null) {
                                stopTrackSafely(trackToRelease)
                                releaseTrackSafely(trackToRelease)
                            }
                        }
                        if (audioManager != null) {
                            if (deviceCallbackRegistered) {
                                runCatching {
                                    audioManager.unregisterAudioDeviceCallback(deviceCallback)
                                }.onFailure { e ->
                                    Log.w(TAG, "Failed to unregister audio device callback", e)
                                }
                            }
                            if (volumeRaised && previousVolume >= 0) {
                                restoreSpeakerVolumeSafely(audioManager, previousVolume)
                            }
                            if (focusGranted) {
                                runCatching {
                                    audioManager.abandonAudioFocusRequest(focusRequest)
                                }.onFailure { e ->
                                    Log.w(TAG, "Failed to abandon audio focus", e)
                                }
                            }
                        }
                        workerThread = null
                        running.set(false)
                        mainHandler.post {
                            if (sessionId.get() == sid) {
                                onComplete()
                            }
                        }
                    }
                },
                TAG,
            )
        workerThread = thread
        thread.start()
        return StartResult.STARTED
    }

    fun stop() {
        cancelRequested.set(true)
        synchronized(trackLock) {
            activeTrack?.let { stopTrackSafely(it) }
        }
        workerThread?.interrupt()
    }

    fun release() {
        sessionId.incrementAndGet()
        stop()
        mainHandler.removeCallbacksAndMessages(null)
        val audioManager = appContext.getSystemService(AudioManager::class.java) ?: return
        if (!hasExternalHeadset(audioManager)) {
            val savedVol = cancelPendingRestore(audioManager)
            if (savedVol >= 0) {
                runCatching {
                    audioManager.setStreamVolume(AudioManager.STREAM_MUSIC, savedVol, 0)
                }.onFailure { e -> Log.w(TAG, "Failed to restore speaker volume on release", e) }
            }
        }
    }

    private fun stopTrackSafely(track: AudioTrack) {
        if (track.state != AudioTrack.STATE_INITIALIZED) return
        if (track.playState == AudioTrack.PLAYSTATE_PLAYING) {
            try {
                track.pause()
            } catch (e: IllegalStateException) {
                Log.w(TAG, "AudioTrack pause failed", e)
            }
        }
        if (track.playState != AudioTrack.PLAYSTATE_STOPPED) {
            try {
                track.flush()
            } catch (e: IllegalStateException) {
                Log.w(TAG, "AudioTrack flush failed", e)
            }
            try {
                track.stop()
            } catch (e: IllegalStateException) {
                Log.w(TAG, "AudioTrack stop failed", e)
            }
        }
    }

    private fun releaseTrackSafely(track: AudioTrack) {
        try {
            track.release()
        } catch (e: IllegalStateException) {
            Log.w(TAG, "AudioTrack release failed", e)
        } catch (e: RuntimeException) {
            Log.w(TAG, "AudioTrack release failed", e)
        }
    }

    private fun restoreSpeakerVolumeSafely(audioManager: AudioManager, speakerVolume: Int) {
        if (!hasExternalHeadset(audioManager)) {
            runCatching {
                audioManager.setStreamVolume(AudioManager.STREAM_MUSIC, speakerVolume, 0)
            }
            return
        }
        Log.i(TAG, "External audio device active on teardown; deferring speaker volume restore")
        scheduleDeferredSpeakerRestore(audioManager, speakerVolume)
    }

    private fun scheduleDeferredSpeakerRestore(audioManager: AudioManager, speakerVolume: Int) {
        synchronized(restoreLock) {
            pendingRestoreCallback?.let { old ->
                runCatching { audioManager.unregisterAudioDeviceCallback(old) }
                pendingRestoreCallback = null
            }
            pendingRestoreVolume = speakerVolume
            val callback =
                object : AudioDeviceCallback() {
                    override fun onAudioDevicesRemoved(
                        removedDevices: Array<out AudioDeviceInfo>
                    ) {
                        if (hasExternalHeadset(audioManager)) return
                        val volToRestore =
                            synchronized(restoreLock) {
                                if (pendingRestoreCallback !== this) return
                                pendingRestoreCallback = null
                                val vol = pendingRestoreVolume
                                pendingRestoreVolume = -1
                                vol
                            }
                        runCatching { audioManager.unregisterAudioDeviceCallback(this) }
                        if (volToRestore >= 0 && !running.get()) {
                            Log.i(TAG, "Restoring deferred speaker volume=$volToRestore")
                            runCatching {
                                audioManager.setStreamVolume(
                                    AudioManager.STREAM_MUSIC,
                                    volToRestore,
                                    0,
                                )
                            }
                        }
                    }
                }
            pendingRestoreCallback = callback
            runCatching { audioManager.registerAudioDeviceCallback(callback, mainHandler) }
                .onFailure {
                    pendingRestoreCallback = null
                    pendingRestoreVolume = -1
                }
        }
    }

    private fun cancelPendingRestore(audioManager: AudioManager): Int =
        synchronized(restoreLock) {
            pendingRestoreCallback?.let { cb ->
                runCatching { audioManager.unregisterAudioDeviceCallback(cb) }
                pendingRestoreCallback = null
            }
            val saved = pendingRestoreVolume
            pendingRestoreVolume = -1
            saved
        }

    private fun hasExternalHeadset(audioManager: AudioManager): Boolean =
        audioManager.getDevices(AudioManager.GET_DEVICES_OUTPUTS).any {
            it.isSink && it.type in EXTERNAL_HEADSET_TYPES
        }

    private fun buildToneChunk(): ShortArray {
        val count = SAMPLE_RATE / CHUNKS_PER_SECOND
        val samples = ShortArray(count)
        val cycles = round(TONE_FREQ_HZ / CHUNKS_PER_SECOND).coerceAtLeast(1.0)
        val twoPiCycles = 2.0 * PI * cycles / count
        for (i in 0 until count) {
            val value = sin(twoPiCycles * i) * AMPLITUDE
            samples[i] =
                value.toInt().coerceIn(Short.MIN_VALUE.toInt(), Short.MAX_VALUE.toInt()).toShort()
        }
        return samples
    }

    companion object {
        private const val TAG = "SpeakerCleaner"
        private const val SAMPLE_RATE = 44100
        private const val CHUNKS_PER_SECOND = 10
        private const val TONE_FREQ_HZ = 170.0
        private const val DURATION_SECONDS = 30
        private const val AMPLITUDE = 28000.0

        private val EXTERNAL_HEADSET_TYPES =
            setOf(
                AudioDeviceInfo.TYPE_WIRED_HEADSET,
                AudioDeviceInfo.TYPE_WIRED_HEADPHONES,
                AudioDeviceInfo.TYPE_USB_DEVICE,
                AudioDeviceInfo.TYPE_USB_HEADSET,
                AudioDeviceInfo.TYPE_BLUETOOTH_SCO,
                AudioDeviceInfo.TYPE_BLUETOOTH_A2DP,
                AudioDeviceInfo.TYPE_BLE_HEADSET,
                AudioDeviceInfo.TYPE_BLE_SPEAKER,
                AudioDeviceInfo.TYPE_BLE_BROADCAST,
                AudioDeviceInfo.TYPE_HEARING_AID,
                AudioDeviceInfo.TYPE_AUX_LINE,
                AudioDeviceInfo.TYPE_HDMI,
                AudioDeviceInfo.TYPE_LINE_ANALOG,
                AudioDeviceInfo.TYPE_LINE_DIGITAL,
            )
    }
}
