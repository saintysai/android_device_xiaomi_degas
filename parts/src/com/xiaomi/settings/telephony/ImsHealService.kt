/*
 * SPDX-FileCopyrightText: The LineageOS Project
 * SPDX-License-Identifier: Apache-2.0
 */

package com.xiaomi.settings.telephony

import android.app.Service
import android.content.Context
import android.content.Intent
import android.net.ConnectivityManager
import android.net.Network
import android.net.NetworkCapabilities
import android.net.NetworkRequest
import android.net.TelephonyNetworkSpecifier
import android.os.Handler
import android.os.HandlerThread
import android.os.IBinder
import android.os.SystemClock
import android.os.UserHandle
import android.provider.Settings
import android.telecom.TelecomManager
import android.telephony.AccessNetworkConstants
import android.telephony.NetworkRegistrationInfo
import android.telephony.ServiceState
import android.telephony.SubscriptionInfo
import android.telephony.SubscriptionManager
import android.telephony.TelephonyCallback
import android.telephony.TelephonyManager
import android.telephony.ims.ImsMmTelManager
import android.util.Log
import java.util.concurrent.CountDownLatch
import java.util.concurrent.Executor
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean

class ImsHealService : Service() {
    private class SubHealState(
        val subId: Int,
        val telephonyManager: TelephonyManager,
        val callback: TelephonyCallback,
        val checkRunnable: Runnable,
    ) {
        var strikes: Int = 0
        var attempts: Int = 0
        var quietUntilElapsedMs: Long = 0L
        var checkScheduled: Boolean = false
        var deferredForCall: Boolean = false
        var lastServiceState: ServiceState? = null
    }

    private inner class SubTelephonyCallback(private val subId: Int) :
        TelephonyCallback(),
        TelephonyCallback.ServiceStateListener,
        TelephonyCallback.CallStateListener {

        override fun onServiceStateChanged(serviceState: ServiceState) {
            handleServiceStateChanged(subId, serviceState)
        }

        override fun onCallStateChanged(state: Int) {
            if (destroyed) return
            if (state == TelephonyManager.CALL_STATE_IDLE) {
                resumeChecksDeferredForCall()
            }
        }
    }

    private var handlerThread: HandlerThread? = null
    private var handler: Handler? = null
    private var handlerExecutor: Executor? = null

    private var globalModeSanitized = false
    private val healedSubIds = mutableSetOf<Int>()
    private val trackedSubs = LinkedHashMap<Int, SubHealState>()
    private val activeImsNetworks = LinkedHashMap<Network, Int?>()

    private var imsCallbackRegistered = false
    private var subListenerRegistered = false

    private val radioLock = Any()
    @Volatile private var destroyed = false
    private val radioDownTms = LinkedHashMap<Int, TelephonyManager>()

    private val subscriptionsChangedListener =
        object : SubscriptionManager.OnSubscriptionsChangedListener() {
            override fun onSubscriptionsChanged() {
                if (!destroyed) {
                    syncActiveSubscriptions()
                }
            }
        }

    private val imsNetworkCallback =
        object : ConnectivityManager.NetworkCallback() {
            override fun onAvailable(network: Network) {
                if (destroyed) return
                val cm = getSystemService(ConnectivityManager::class.java)
                val caps = cm?.getNetworkCapabilities(network)
                val subId = extractSubId(caps)
                activeImsNetworks[network] = subId
                onImsAvailable(subId)
            }

            override fun onCapabilitiesChanged(
                network: Network,
                networkCapabilities: NetworkCapabilities,
            ) {
                if (destroyed) return
                if (!networkCapabilities.hasCapability(NetworkCapabilities.NET_CAPABILITY_IMS)) {
                    return
                }
                val subId = extractSubId(networkCapabilities)
                activeImsNetworks[network] = subId
                onImsAvailable(subId)
            }

            override fun onLost(network: Network) {
                if (destroyed) return
                val lostSubId = activeImsNetworks.remove(network)
                if (DEBUG) Log.d(TAG, "IMS network lost (sub=$lostSubId)")
                if (lostSubId != null) {
                    scheduleCheck(lostSubId, STRIKE_INTERVAL_MS)
                } else {
                    for (subId in trackedSubs.keys) {
                        scheduleCheck(subId, STRIKE_INTERVAL_MS)
                    }
                }
            }
        }

    override fun onCreate() {
        super.onCreate()
        if (DEBUG) Log.d(TAG, "onCreate")
        val thread = HandlerThread(TAG).apply { start() }
        val workerHandler = Handler(thread.looper)
        val executor = Executor { runnable -> postToWorker { runnable.run() } }
        handlerThread = thread
        handler = workerHandler
        handlerExecutor = executor

        val imsRequest =
            NetworkRequest.Builder()
                .addCapability(NetworkCapabilities.NET_CAPABILITY_IMS)
                .build()
        runCatching {
            getSystemService(ConnectivityManager::class.java)?.let { cm ->
                cm.registerNetworkCallback(imsRequest, imsNetworkCallback, workerHandler)
                imsCallbackRegistered = true
            }
        }.onFailure { e -> Log.w(TAG, "cannot register IMS network callback", e) }

        runCatching {
            getSystemService(SubscriptionManager::class.java)?.let { sm ->
                sm.addOnSubscriptionsChangedListener(executor, subscriptionsChangedListener)
                subListenerRegistered = true
            }
        }.onFailure { e -> Log.w(TAG, "cannot register subscriptions listener", e) }

        postToWorker { syncActiveSubscriptions() }
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int = START_STICKY

    override fun onDestroy() {
        val toRestore: List<TelephonyManager>
        synchronized(radioLock) {
            destroyed = true
            toRestore = radioDownTms.values.toList()
            radioDownTms.clear()
        }

        if (imsCallbackRegistered) {
            runCatching {
                getSystemService(ConnectivityManager::class.java)
                    ?.unregisterNetworkCallback(imsNetworkCallback)
            }.onFailure { e -> Log.w(TAG, "cannot unregister IMS network callback", e) }
            imsCallbackRegistered = false
        }
        if (subListenerRegistered) {
            runCatching {
                getSystemService(SubscriptionManager::class.java)
                    ?.removeOnSubscriptionsChangedListener(subscriptionsChangedListener)
            }.onFailure { e -> Log.w(TAG, "cannot remove subscriptions listener", e) }
            subListenerRegistered = false
        }

        val workerHandler = handler
        val thread = handlerThread
        workerHandler?.removeCallbacksAndMessages(null)
        val radioRestored = AtomicBoolean(false)
        val teardownLatch = CountDownLatch(1)
        val posted =
            if (workerHandler != null && thread != null && thread.isAlive) {
                workerHandler.post {
                    try {
                        unregisterAllSubCallbacks()
                        activeImsNetworks.clear()
                        restoreRadioPower(toRestore, radioRestored)
                    } finally {
                        teardownLatch.countDown()
                    }
                }
            } else {
                false
            }
        if (posted) {
            val completed =
                try {
                    teardownLatch.await(DESTROY_RESTORE_WAIT_MS, TimeUnit.MILLISECONDS)
                } catch (e: InterruptedException) {
                    Thread.currentThread().interrupt()
                    Log.w(TAG, "interrupted while awaiting teardown", e)
                    false
                }
            if (!completed && toRestore.isNotEmpty()) {
                Log.w(TAG, "teardown wait incomplete; restoring radio power directly")
                restoreRadioPower(toRestore, radioRestored)
            }
        } else {
            restoreRadioPower(toRestore, radioRestored)
        }
        thread?.quitSafely()
        handlerExecutor = null
        handler = null
        handlerThread = null
        super.onDestroy()
    }

    override fun onBind(intent: Intent?): IBinder? = null

    private fun postToWorker(action: () -> Unit): Boolean {
        if (destroyed) return false
        val thread = handlerThread ?: return false
        val workerHandler = handler ?: return false
        if (!thread.isAlive) return false
        return workerHandler.post {
            if (!destroyed) {
                action()
            }
        }
    }

    private fun registerSubCallback(subId: Int, baseTm: TelephonyManager) {
        if (destroyed || trackedSubs.containsKey(subId)) return
        val executor = handlerExecutor ?: return
        val tm = baseTm.createForSubscriptionId(subId)
        val callback = SubTelephonyCallback(subId)
        val checkRunnable = Runnable { evaluateSub(subId) }
        val state = SubHealState(subId, tm, callback, checkRunnable)
        state.lastServiceState = runCatching { tm.serviceState }.getOrNull()
        runCatching { tm.registerTelephonyCallback(executor, callback) }
            .onSuccess {
                trackedSubs[subId] = state
                if (DEBUG) Log.d(TAG, "Tracking sub $subId")
                if (isOnLteOrNr(state.lastServiceState) && !hasImsNetworkForSub(subId)) {
                    scheduleCheck(subId, INITIAL_CHECK_DELAY_MS)
                }
            }
            .onFailure { e -> Log.w(TAG, "cannot register TelephonyCallback for sub $subId", e) }
    }

    private fun unregisterSubCallback(state: SubHealState) {
        handler?.removeCallbacks(state.checkRunnable)
        state.checkScheduled = false
        runCatching { state.telephonyManager.unregisterTelephonyCallback(state.callback) }
            .onFailure { e ->
                Log.w(TAG, "cannot unregister TelephonyCallback for sub ${state.subId}", e)
            }
    }

    private fun unregisterAllSubCallbacks() {
        for (state in trackedSubs.values) {
            unregisterSubCallback(state)
        }
        trackedSubs.clear()
    }

    private fun restoreRadioPower(tms: List<TelephonyManager>, restored: AtomicBoolean) {
        if (tms.isEmpty() || !restored.compareAndSet(false, true)) return
        for (tm in tms) {
            runCatching { tm.setRadioPower(true) }
                .onFailure { e -> Log.e(TAG, "cannot restore radio power on destroy", e) }
        }
    }

    private fun syncActiveSubscriptions() {
        if (destroyed) return
        val subManager = getSystemService(SubscriptionManager::class.java) ?: return
        val baseTm = getSystemService(TelephonyManager::class.java) ?: return

        val activeSubs: List<SubscriptionInfo> =
            try {
                subManager.activeSubscriptionInfoList.orEmpty()
            } catch (e: Exception) {
                Log.w(TAG, "cannot query active subscriptions", e)
                return
            }

        healAllowedNetworkTypes(activeSubs, baseTm)

        val activeIds =
            activeSubs
                .map { it.subscriptionId }
                .filter { SubscriptionManager.isValidSubscriptionId(it) }
                .toSet()

        val removed = trackedSubs.keys.filter { it !in activeIds }
        for (subId in removed) {
            val state = trackedSubs.remove(subId) ?: continue
            unregisterSubCallback(state)
            healedSubIds.remove(subId)
            if (DEBUG) Log.d(TAG, "Stopped tracking removed sub $subId")
        }

        for (subId in activeIds) {
            registerSubCallback(subId, baseTm)
        }
    }

    private fun handleServiceStateChanged(subId: Int, serviceState: ServiceState) {
        if (destroyed) return
        val state = trackedSubs[subId] ?: return
        state.lastServiceState = serviceState
        if (!isOnLteOrNr(serviceState)) {
            resetSub(state)
            return
        }
        if (hasImsNetworkForSub(subId)) {
            resetSub(state)
            return
        }
        if (!state.checkScheduled && state.attempts < MAX_ATTEMPTS) {
            scheduleCheck(subId, STRIKE_INTERVAL_MS)
        }
    }

    private fun onImsAvailable(subId: Int?) {
        if (destroyed) return
        if (subId != null) {
            trackedSubs[subId]?.let { resetSub(it) }
        } else {
            for (state in trackedSubs.values) {
                resetSub(state)
            }
        }
    }

    private fun resumeChecksDeferredForCall() {
        if (destroyed || isAnyCallActive()) return
        for (state in trackedSubs.values) {
            if (!state.deferredForCall) continue
            state.deferredForCall = false
            scheduleCheck(state.subId, STRIKE_INTERVAL_MS)
        }
    }

    private fun scheduleCheck(subId: Int, delayMs: Long) {
        if (destroyed) return
        val workerHandler = handler ?: return
        val state = trackedSubs[subId] ?: return
        workerHandler.removeCallbacks(state.checkRunnable)
        state.checkScheduled = workerHandler.postDelayed(state.checkRunnable, delayMs)
    }

    private fun resetSub(state: SubHealState) {
        if (state.strikes != 0 || state.attempts != 0 || state.checkScheduled) {
            if (DEBUG) Log.d(TAG, "sub ${state.subId} healthy/idle, clearing counters")
        }
        handler?.removeCallbacks(state.checkRunnable)
        state.checkScheduled = false
        state.deferredForCall = false
        state.strikes = 0
        state.attempts = 0
        state.quietUntilElapsedMs = 0L
    }

    private fun evaluateSub(subId: Int) {
        if (destroyed) return
        val state = trackedSubs[subId] ?: return
        state.checkScheduled = false

        if (hasImsNetworkForSub(subId)) {
            resetSub(state)
            return
        }

        val serviceState =
            state.lastServiceState ?: runCatching { state.telephonyManager.serviceState }.getOrNull()
        if (!isOnLteOrNr(serviceState)) {
            resetSub(state)
            return
        }

        val volteEnabled =
            try {
                ImsMmTelManager.createForSubscriptionId(subId).isAdvancedCallingSettingEnabled
            } catch (e: Exception) {
                if (DEBUG) Log.d(TAG, "cannot read VoLTE setting for sub $subId", e)
                return
            }
        if (!volteEnabled) {
            resetSub(state)
            return
        }

        if (isAnyCallActive()) {
            if (DEBUG) Log.d(TAG, "call active across device, deferring IMS heal for sub $subId")
            state.deferredForCall = true
            return
        }

        state.strikes++
        if (DEBUG) {
            Log.d(TAG, "sub $subId no IMS on LTE/NR, strike ${state.strikes}/$STRIKES_BEFORE_POKE")
        }
        if (state.strikes < STRIKES_BEFORE_POKE) {
            scheduleCheck(subId, STRIKE_INTERVAL_MS)
            return
        }

        if (state.attempts >= MAX_ATTEMPTS) {
            if (DEBUG) Log.d(TAG, "sub $subId giving up after ${state.attempts} pokes")
            return
        }

        val now = SystemClock.elapsedRealtime()
        if (now < state.quietUntilElapsedMs) {
            scheduleCheck(subId, state.quietUntilElapsedMs - now)
            return
        }

        if (!poke(state)) {
            scheduleCheck(subId, POKE_GAP_MS + 1_000L)
            return
        }
        state.attempts++
        state.strikes = 0
        state.quietUntilElapsedMs = now + COOLDOWN_MS
        if (state.attempts < MAX_ATTEMPTS) {
            scheduleCheck(subId, POST_POKE_VERIFY_DELAY_MS)
        }
    }

    private fun poke(state: SubHealState): Boolean {
        val subId = state.subId
        val tm = state.telephonyManager
        val workerHandler = handler ?: return false
        synchronized(radioLock) {
            if (destroyed) return false
            if (radioDownTms.isNotEmpty()) {
                if (DEBUG) Log.d(TAG, "another radio poke is already in flight; skipping sub $subId")
                return false
            }
            Log.i(
                TAG,
                "sub $subId IMS missing on LTE/NR, cycling radio power (attempt ${state.attempts + 1})",
            )
            try {
                tm.setRadioPower(false)
                radioDownTms[subId] = tm
            } catch (e: Exception) {
                Log.e(TAG, "cannot power the radio down for sub $subId", e)
                return false
            }
        }
        val scheduled =
            workerHandler.postDelayed(
                {
                    val toRestore =
                        synchronized(radioLock) {
                            if (destroyed) return@postDelayed
                            radioDownTms.remove(subId)
                        } ?: return@postDelayed
                    try {
                        toRestore.setRadioPower(true)
                    } catch (e: Exception) {
                        Log.e(TAG, "cannot power the radio back up for sub $subId", e)
                    }
                },
                POKE_GAP_MS,
            )
        if (!scheduled) {
            val fallback = synchronized(radioLock) { radioDownTms.remove(subId) }
            if (fallback != null) {
                runCatching { fallback.setRadioPower(true) }
                    .onFailure { e ->
                        Log.e(TAG, "cannot power the radio back up for sub $subId", e)
                    }
            }
            return false
        }
        return true
    }

    private fun hasImsNetworkForSub(subId: Int): Boolean {
        if (activeImsNetworks.isEmpty()) return false
        for (netSubId in activeImsNetworks.values) {
            if (netSubId == subId) return true
            if (netSubId == null && trackedSubs.size <= 1) return true
        }
        return false
    }

    private fun extractSubId(caps: NetworkCapabilities?): Int? {
        val spec = caps?.networkSpecifier as? TelephonyNetworkSpecifier ?: return null
        val subId = spec.subscriptionId
        return if (SubscriptionManager.isValidSubscriptionId(subId)) subId else null
    }

    private fun isAnyCallActive(): Boolean {
        val telecomInCall =
            runCatching { getSystemService(TelecomManager::class.java)?.isInCall == true }
                .getOrDefault(false)
        if (telecomInCall) return true
        for (state in trackedSubs.values) {
            val callState =
                runCatching { state.telephonyManager.callStateForSubscription }
                    .getOrDefault(TelephonyManager.CALL_STATE_IDLE)
            if (callState != TelephonyManager.CALL_STATE_IDLE) return true
        }
        return false
    }

    private fun isOnLteOrNr(serviceState: ServiceState?): Boolean {
        val registrationInfo =
            serviceState?.getNetworkRegistrationInfo(
                NetworkRegistrationInfo.DOMAIN_PS,
                AccessNetworkConstants.TRANSPORT_TYPE_WWAN,
            ) ?: return false
        if (!registrationInfo.isRegistered) return false
        return when (registrationInfo.accessNetworkTechnology) {
            TelephonyManager.NETWORK_TYPE_LTE,
            TelephonyManager.NETWORK_TYPE_LTE_CA,
            TelephonyManager.NETWORK_TYPE_NR -> true
            else -> false
        }
    }

    private fun healAllowedNetworkTypes(
        activeSubs: List<SubscriptionInfo>,
        baseTm: TelephonyManager,
    ) {
        if (!globalModeSanitized) {
            try {
                val rawModes = Settings.Global.getString(contentResolver, PREFERRED_NETWORK_MODE)
                if (!rawModes.isNullOrEmpty()) {
                    val parts = rawModes.split(",")
                    if (parts.any { it.trim() in INVALID_MODES }) {
                        val sanitized =
                            parts.joinToString(",") { part ->
                                if (part.trim() in INVALID_MODES) SAFE_DEFAULT_MODE else part.trim()
                            }
                        Settings.Global.putString(
                            contentResolver,
                            PREFERRED_NETWORK_MODE,
                            sanitized,
                        )
                        Log.i(TAG, "Sanitized $PREFERRED_NETWORK_MODE: $rawModes -> $sanitized")
                    }
                }
                globalModeSanitized = true
            } catch (e: Exception) {
                Log.w(TAG, "cannot sanitize $PREFERRED_NETWORK_MODE", e)
            }
        }

        for (subInfo in activeSubs) {
            val subId = subInfo.subscriptionId
            if (!SubscriptionManager.isValidSubscriptionId(subId)) continue
            if (subId in healedSubIds) continue

            val perSubKey = "$PREFERRED_NETWORK_MODE$subId"
            runCatching {
                val rawPerSub = Settings.Global.getString(contentResolver, perSubKey)?.trim()
                if (rawPerSub != null && rawPerSub in INVALID_MODES) {
                    Settings.Global.putString(contentResolver, perSubKey, SAFE_DEFAULT_MODE)
                    Log.i(TAG, "Sanitized $perSubKey: $rawPerSub -> $SAFE_DEFAULT_MODE")
                }
            }.onFailure { e -> Log.w(TAG, "cannot sanitize $perSubKey", e) }

            try {
                val tm = baseTm.createForSubscriptionId(subId)
                val userMask =
                    tm.getAllowedNetworkTypesForReason(
                        TelephonyManager.ALLOWED_NETWORK_TYPES_REASON_USER
                    )
                val hasInvalidMtkBits = (userMask and RAF_INVALID_MTK) != 0L
                val hasLteOrNr = (userMask and RAF_LTE_OR_NR) != 0L
                val missingRequiredBase =
                    (userMask and RAF_GSM) == 0L || (hasLteOrNr && (userMask and RAF_WCDMA) == 0L)

                if (userMask != 0L && !hasInvalidMtkBits && !missingRequiredBase) {
                    healedSubIds.add(subId)
                    continue
                }

                val healedMask =
                    when {
                        userMask == 0L -> RAF_NR_LTE_GSM_WCDMA
                        (userMask and TelephonyManager.NETWORK_TYPE_BITMASK_NR) != 0L ->
                            RAF_NR_LTE_GSM_WCDMA
                        (userMask and
                            (TelephonyManager.NETWORK_TYPE_BITMASK_LTE or
                                TelephonyManager.NETWORK_TYPE_BITMASK_LTE_CA)) != 0L ->
                            RAF_LTE_GSM_WCDMA
                        else -> RAF_GSM_WCDMA
                    }
                Log.i(
                    TAG,
                    "Healing invalid user allowed network types for sub $subId: $userMask -> $healedMask",
                )
                tm.setAllowedNetworkTypesForReason(
                    TelephonyManager.ALLOWED_NETWORK_TYPES_REASON_USER,
                    healedMask,
                )
                healedSubIds.add(subId)
            } catch (e: Exception) {
                Log.w(TAG, "cannot heal allowed network types for sub $subId", e)
            }
        }
    }

    companion object {
        private const val TAG = "ImsHeal"
        private val DEBUG = Log.isLoggable(TAG, Log.DEBUG)
        private const val PREFERRED_NETWORK_MODE = "preferred_network_mode"
        private const val SAFE_DEFAULT_MODE = "26"
        private val INVALID_MODES = setOf("35", "33", "32")

        private val RAF_GSM =
            TelephonyManager.NETWORK_TYPE_BITMASK_GSM or
                TelephonyManager.NETWORK_TYPE_BITMASK_GPRS or
                TelephonyManager.NETWORK_TYPE_BITMASK_EDGE

        private val RAF_WCDMA =
            TelephonyManager.NETWORK_TYPE_BITMASK_UMTS or
                TelephonyManager.NETWORK_TYPE_BITMASK_HSDPA or
                TelephonyManager.NETWORK_TYPE_BITMASK_HSUPA or
                TelephonyManager.NETWORK_TYPE_BITMASK_HSPA or
                TelephonyManager.NETWORK_TYPE_BITMASK_HSPAP

        private val RAF_CDMA =
            TelephonyManager.NETWORK_TYPE_BITMASK_CDMA or
                TelephonyManager.NETWORK_TYPE_BITMASK_1xRTT or
                TelephonyManager.NETWORK_TYPE_BITMASK_EVDO_0 or
                TelephonyManager.NETWORK_TYPE_BITMASK_EVDO_A or
                TelephonyManager.NETWORK_TYPE_BITMASK_EVDO_B or
                TelephonyManager.NETWORK_TYPE_BITMASK_EHRPD

        private val RAF_INVALID_MTK =
            TelephonyManager.NETWORK_TYPE_BITMASK_TD_SCDMA or RAF_CDMA

        private val RAF_LTE_OR_NR =
            TelephonyManager.NETWORK_TYPE_BITMASK_LTE or
                TelephonyManager.NETWORK_TYPE_BITMASK_LTE_CA or
                TelephonyManager.NETWORK_TYPE_BITMASK_NR

        private val RAF_GSM_WCDMA = RAF_GSM or RAF_WCDMA
        private val RAF_LTE_GSM_WCDMA =
            RAF_GSM_WCDMA or
                TelephonyManager.NETWORK_TYPE_BITMASK_LTE or
                TelephonyManager.NETWORK_TYPE_BITMASK_LTE_CA
        private val RAF_NR_LTE_GSM_WCDMA =
            RAF_LTE_GSM_WCDMA or TelephonyManager.NETWORK_TYPE_BITMASK_NR

        private const val INITIAL_CHECK_DELAY_MS = 60_000L
        private const val STRIKE_INTERVAL_MS = 15_000L
        private const val POST_POKE_VERIFY_DELAY_MS = 30_000L
        private const val STRIKES_BEFORE_POKE = 3
        private const val POKE_GAP_MS = 3_000L
        private const val COOLDOWN_MS = 180_000L
        private const val MAX_ATTEMPTS = 3
        private const val DESTROY_RESTORE_WAIT_MS = 500L

        fun startService(context: Context) {
            context.startServiceAsUser(
                Intent(context, ImsHealService::class.java),
                UserHandle.CURRENT,
            )
        }
    }
}
