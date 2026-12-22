/*
 * SPDX-FileCopyrightText: The LineageOS Project
 * SPDX-License-Identifier: Apache-2.0
 */

package com.xiaomi.settings.touch

import android.os.DeadObjectException
import android.os.Parcel
import android.util.Log
import com.xiaomi.settings.VendorService

object TouchFeatureWrapper {
    private const val TAG = "TouchFeatureWrapper"

    private const val DESCRIPTOR = "vendor.xiaomi.hw.touchfeature.ITouchFeature"
    private const val TOUCH_ID = 0

    private const val TRANSACTION_GET_MODE_DEF_VALUE = 2
    private const val TRANSACTION_GET_MODE_MAX_VALUE = 3
    private const val TRANSACTION_GET_MODE_MIN_VALUE = 4
    private const val TRANSACTION_MODE_RESET = 7
    private const val TRANSACTION_SET_MODE_VALUE = 9

    const val MODE_TOUCH_GAME_MODE = 0
    const val MODE_TOUCH_UP_THRESHOLD = 2
    const val MODE_TOUCH_TOLERANCE = 3
    const val MODE_TOUCH_EDGE_FILTER = 7
    const val MODE_TOUCH_REPORT_RATE = 9
    const val MODE_TOUCH_FOD_ENABLE = 10
    const val MODE_TOUCH_AOD = 11
    const val MODE_TOUCH_DOUBLETAP = 14
    const val MODE_TOUCH_GOODIX_REPORT_RATE = 202

    private val service = VendorService("$DESCRIPTOR/default")

    fun setModeValueStatus(mode: Int, value: Int): Int? =
        transact(TRANSACTION_SET_MODE_VALUE, mode, value)

    fun setModeValue(mode: Int, value: Int): Boolean {
        val rc = setModeValueStatus(mode, value)
        if (rc == null || rc < 0) {
            Log.w(TAG, "setModeValue(mode=$mode, val=$value) failed rc=$rc")
            return false
        }
        return true
    }

    fun getModeDefaultValue(mode: Int): Int? = transact(TRANSACTION_GET_MODE_DEF_VALUE, mode)

    fun getModeMaxValue(mode: Int): Int? = transact(TRANSACTION_GET_MODE_MAX_VALUE, mode)

    fun getModeMinValue(mode: Int): Int? = transact(TRANSACTION_GET_MODE_MIN_VALUE, mode)

    fun modeReset(mode: Int): Boolean {
        if (mode == MODE_TOUCH_GAME_MODE) {
            Log.w(TAG, "Refusing modeReset on game mode 0")
            return false
        }
        val rc = transact(TRANSACTION_MODE_RESET, mode)
        if (rc == null || rc < 0) {
            Log.w(TAG, "modeReset(mode=$mode) failed rc=$rc")
            return false
        }
        return true
    }

    private fun transact(code: Int, vararg args: Int): Int? {
        val binder =
            service.get()
                ?: run {
                    Log.e(TAG, "touchfeature service is null!")
                    return null
                }
        val data = Parcel.obtain()
        val reply = Parcel.obtain()
        return try {
            data.writeInterfaceToken(DESCRIPTOR)
            data.writeInt(TOUCH_ID)
            args.forEach { data.writeInt(it) }
            if (!binder.transact(code, data, reply, 0)) {
                Log.e(TAG, "transact $code returned false")
                return null
            }
            reply.readException()
            if (reply.dataAvail() >= 4) reply.readInt() else 0
        } catch (e: DeadObjectException) {
            Log.w(TAG, "touchfeature service died during transact $code", e)
            service.drop(binder)
            null
        } catch (e: Exception) {
            Log.e(TAG, "transact $code failed!", e)
            null
        } finally {
            reply.recycle()
            data.recycle()
        }
    }
}
