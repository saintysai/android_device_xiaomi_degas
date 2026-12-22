/*
 * SPDX-FileCopyrightText: Paranoid Android
 * SPDX-License-Identifier: Apache-2.0
 */

package com.xiaomi.settings.display

import android.os.DeadObjectException
import android.util.Log
import com.xiaomi.settings.VendorService
import vendor.xiaomi.hardware.displayfeature_aidl.IDisplayFeature

object DisplayFeatureWrapper {
    private const val TAG = "DisplayFeatureWrapper"
    private val DEBUG = Log.isLoggable(TAG, Log.DEBUG)

    const val MODE_TRUE_TONE = 32
    const val COOKIE_DEFAULT = 255

    private val service = VendorService("${IDisplayFeature.DESCRIPTOR}/default")

    fun setFeature(mode: Int, value: Int, cookie: Int) {
        val binder =
            service.get()
                ?: run {
                    Log.e(TAG, "displayFeature is null!")
                    return
                }
        if (DEBUG) Log.d(TAG, "setFeature: mode=$mode, value=$value, cookie=$cookie")
        try {
            IDisplayFeature.Stub.asInterface(binder)
                .setFeature(/*displayId*/ 0, mode, value, cookie)
        } catch (e: DeadObjectException) {
            Log.w(TAG, "displayFeature service died during setFeature", e)
            service.drop(binder)
        } catch (e: Exception) {
            Log.e(TAG, "setFeature failed!", e)
        }
    }
}
