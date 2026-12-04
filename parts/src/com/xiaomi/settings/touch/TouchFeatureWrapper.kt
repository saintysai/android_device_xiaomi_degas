/*
 * SPDX-FileCopyrightText: The LineageOS Project
 * SPDX-License-Identifier: Apache-2.0
 */

package com.xiaomi.settings.touch

import android.os.Binder
import android.os.DeadObjectException
import android.os.IBinder
import android.os.Looper
import android.os.Parcel
import android.os.RemoteException
import android.os.ServiceManager
import android.util.Log

object TouchFeatureWrapper {
    private const val TAG = "TouchFeatureWrapper"
    private val DEBUG = Log.isLoggable(TAG, Log.DEBUG)

    private const val DESCRIPTOR = "vendor.xiaomi.hw.touchfeature.ITouchFeature"
    private const val SERVICE = "$DESCRIPTOR/default"

    private const val TRANSACTION_GET_MODE_CUR_VALUE = 1
    private const val TRANSACTION_GET_MODE_DEF_VALUE = 2
    private const val TRANSACTION_GET_MODE_MAX_VALUE = 3
    private const val TRANSACTION_GET_MODE_MIN_VALUE = 4
    private const val TRANSACTION_MODE_RESET = 7
    private const val TRANSACTION_SET_MODE_VALUE = 9

    const val TOUCH_ID_PRIMARY = 0

    const val VALUE_DISABLE = 0
    const val VALUE_ENABLE = 1

    const val MODE_TOUCH_GAME_MODE = 0
    const val MODE_TOUCH_UP_THRESHOLD = 2
    const val MODE_TOUCH_TOLERANCE = 3
    const val MODE_TOUCH_EDGE_FILTER = 7
    const val MODE_TOUCH_REPORT_RATE = 9
    const val MODE_TOUCH_FOD_ENABLE = 10
    const val MODE_TOUCH_DOUBLETAP = 14
    const val MODE_TOUCH_GOODIX_REPORT_RATE = 202

    val REPORT_RATE_MODES =
        intArrayOf(MODE_TOUCH_REPORT_RATE, MODE_TOUCH_GOODIX_REPORT_RATE)

    val TUNING_MODES =
        intArrayOf(MODE_TOUCH_UP_THRESHOLD, MODE_TOUCH_TOLERANCE, MODE_TOUCH_EDGE_FILTER)

    @Volatile private var service: IBinder? = null

    @Synchronized
    private fun clearIfSame(stale: IBinder) {
        if (service === stale) {
            service = null
        }
    }

    @Synchronized
    private fun getService(): IBinder? {
        service?.let { cached ->
            if (cached.isBinderAlive) {
                return cached
            }
            service = null
        }
        return runCatching {
            val rawBinder =
                ServiceManager.checkService(SERVICE)
                    ?: if (Looper.myLooper() != Looper.getMainLooper()) {
                        ServiceManager.waitForDeclaredService(SERVICE)
                    } else {
                        null
                    }
                    ?: return@runCatching null
            val binder = Binder.allowBlocking(rawBinder)
            binder.linkToDeath(
                IBinder.DeathRecipient {
                    if (DEBUG) Log.d(TAG, "serviceDied")
                    clearIfSame(binder)
                },
                0,
            )
            binder
        }
            .onSuccess { service = it }
            .onFailure { e -> Log.e(TAG, "getService failed", e) }
            .getOrNull()
    }

    fun setModeValueStatus(touchId: Int, mode: Int, value: Int): Int? =
        transact(TRANSACTION_SET_MODE_VALUE, touchId, mode, value)

    fun setModeValue(touchId: Int, mode: Int, value: Int): Boolean {
        val rc = setModeValueStatus(touchId, mode, value)
        if (rc == null || rc < 0) {
            Log.w(TAG, "setModeValue(id=$touchId, mode=$mode, val=$value) failed rc=$rc")
            return false
        }
        return true
    }

    fun setModeEnabled(
        mode: Int,
        enabled: Boolean,
        touchId: Int = TOUCH_ID_PRIMARY,
    ): Boolean = setModeValue(touchId, mode, if (enabled) VALUE_ENABLE else VALUE_DISABLE)

    fun getModeCurValue(touchId: Int, mode: Int): Int? =
        transact(TRANSACTION_GET_MODE_CUR_VALUE, touchId, mode)

    fun getModeDefaultValue(touchId: Int, mode: Int): Int? =
        transact(TRANSACTION_GET_MODE_DEF_VALUE, touchId, mode)

    fun getModeMaxValue(touchId: Int, mode: Int): Int? =
        transact(TRANSACTION_GET_MODE_MAX_VALUE, touchId, mode)

    fun getModeMinValue(touchId: Int, mode: Int): Int? =
        transact(TRANSACTION_GET_MODE_MIN_VALUE, touchId, mode)

    fun modeReset(touchId: Int, mode: Int): Boolean {
        if (mode == MODE_TOUCH_GAME_MODE) {
            Log.w(TAG, "Refusing modeReset on game mode 0")
            return false
        }
        val rc = transact(TRANSACTION_MODE_RESET, touchId, mode)
        if (rc == null || rc < 0) {
            Log.w(TAG, "modeReset(id=$touchId, mode=$mode) failed rc=$rc")
            return false
        }
        return true
    }

    private fun transact(code: Int, vararg args: Int): Int? {
        for (attempt in 0..1) {
            val binder =
                getService()
                    ?: run {
                        Log.e(TAG, "touchfeature service is null")
                        return null
                    }
            val data = Parcel.obtain()
            val reply = Parcel.obtain()
            try {
                data.writeInterfaceToken(DESCRIPTOR)
                args.forEach { data.writeInt(it) }
                if (!binder.transact(code, data, reply, 0)) {
                    Log.e(TAG, "transact $code returned false")
                    return null
                }
                reply.readException()
                return if (reply.dataAvail() >= 4) reply.readInt() else 0
            } catch (e: DeadObjectException) {
                Log.w(TAG, "touchfeature service died during transact $code (attempt=$attempt)", e)
                clearIfSame(binder)
            } catch (e: RemoteException) {
                Log.e(TAG, "transact $code remote error", e)
                return null
            } catch (e: RuntimeException) {
                Log.e(TAG, "transact $code failed", e)
                return null
            } finally {
                reply.recycle()
                data.recycle()
            }
        }
        return null
    }
}
