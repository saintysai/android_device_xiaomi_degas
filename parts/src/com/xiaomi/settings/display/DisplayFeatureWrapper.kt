/*
 * SPDX-FileCopyrightText: Paranoid Android
 * SPDX-License-Identifier: Apache-2.0
 */

package com.xiaomi.settings.display

import android.os.Binder
import android.os.DeadObjectException
import android.os.IBinder
import android.os.Looper
import android.os.ServiceManager
import android.util.Log
import vendor.xiaomi.hardware.displayfeature_aidl.IDisplayFeature

object DisplayFeatureWrapper {
    private const val TAG = "DisplayFeatureWrapper"
    private val DEBUG = Log.isLoggable(TAG, Log.DEBUG)

    const val MODE_TRUE_TONE = 32
    const val COOKIE_DEFAULT = 255

    @Volatile private var displayFeature: IDisplayFeature? = null

    @Synchronized
    private fun clearIfSame(stale: IBinder) {
        if (displayFeature?.asBinder() === stale) {
            displayFeature = null
        }
    }

    @Synchronized
    private fun getDisplayFeature(): IDisplayFeature? =
        displayFeature
            ?: runCatching {
                val fqName = "${IDisplayFeature.DESCRIPTOR}/default"
                val rawBinder =
                    ServiceManager.checkService(fqName)
                        ?: if (Looper.myLooper() != Looper.getMainLooper()) {
                            ServiceManager.waitForDeclaredService(fqName)
                        } else {
                            null
                        }
                        ?: return@runCatching null
                val binder = Binder.allowBlocking(rawBinder)
                IDisplayFeature.Stub.asInterface(binder)?.apply {
                    val linkedBinder = asBinder()
                    linkedBinder.linkToDeath(
                        IBinder.DeathRecipient {
                            if (DEBUG) Log.d(TAG, "serviceDied")
                            clearIfSame(linkedBinder)
                        },
                        0,
                    )
                }
            }
                .onSuccess { displayFeature = it }
                .onFailure { e -> Log.e(TAG, "getDisplayFeature failed!", e) }
                .getOrNull()

    fun setFeature(mode: Int, value: Int, cookie: Int) {
        val service =
            getDisplayFeature()
                ?: run {
                    Log.e(TAG, "displayFeature is null!")
                    return
                }
        if (DEBUG) Log.d(TAG, "setFeature: mode=$mode, value=$value, cookie=$cookie")
        try {
            service.setFeature(/*displayId*/ 0, mode, value, cookie)
        } catch (e: DeadObjectException) {
            Log.w(TAG, "displayFeature service died during setFeature", e)
            clearIfSame(service.asBinder())
        } catch (e: Exception) {
            Log.e(TAG, "setFeature failed!", e)
        }
    }
}
