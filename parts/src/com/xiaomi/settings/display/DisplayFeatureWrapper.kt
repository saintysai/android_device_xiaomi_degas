/*
 * SPDX-FileCopyrightText: Paranoid Android
 * SPDX-License-Identifier: Apache-2.0
 */

package com.xiaomi.settings.display

import android.os.Binder
import android.os.DeadObjectException
import android.os.IBinder
import android.os.Looper
import android.os.RemoteException
import android.os.ServiceManager
import android.util.Log
import vendor.xiaomi.hardware.displayfeature_aidl.IDisplayFeature

object DisplayFeatureWrapper {

    private const val TAG = "DisplayFeatureWrapper"
    private val DEBUG = Log.isLoggable(TAG, Log.DEBUG)

    const val DISPLAY_ID_PRIMARY = 0

    const val MODE_COLOR_VIVID = 0
    const val MODE_COLOR_SATURATED = 1
    const val MODE_COLOR_STANDARD = 2
    const val MODE_COLOR_EXPERT = 26
    const val MODE_TRUE_TONE = 32

    const val VALUE_DISABLE = 0
    const val VALUE_ENABLE = 1
    const val VALUE_COLOR_DEFAULT = 2
    const val VALUE_EXPERT_APPLY = 0
    const val VALUE_EXPERT_ORIGINAL = 1
    const val VALUE_EXPERT_P3 = 2
    const val VALUE_EXPERT_SRGB = 3

    const val COOKIE_NONE = 0
    const val COOKIE_EXPERT_APPLY = 10
    const val COOKIE_DEFAULT = 255

    @Volatile private var displayFeature: IDisplayFeature? = null

    @Synchronized
    private fun clearIfSame(stale: IBinder) {
        if (displayFeature?.asBinder() === stale) {
            displayFeature = null
        }
    }

    @Synchronized
    private fun getDisplayFeature(): IDisplayFeature? {
        displayFeature?.let { cached ->
            if (cached.asBinder().isBinderAlive) {
                return cached
            }
            displayFeature = null
        }
        return runCatching {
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
            .onFailure { e -> Log.e(TAG, "getDisplayFeature failed", e) }
            .getOrNull()
    }

    fun setFeature(
        mode: Int,
        value: Int,
        cookie: Int,
        displayId: Int = DISPLAY_ID_PRIMARY,
    ): Boolean {
        for (attempt in 0..1) {
            val service =
                getDisplayFeature()
                    ?: run {
                        Log.e(TAG, "displayFeature is null")
                        return false
                    }
            if (DEBUG) {
                Log.d(
                    TAG,
                    "setFeature: displayId=$displayId, mode=$mode, value=$value, cookie=$cookie",
                )
            }
            try {
                service.setFeature(displayId, mode, value, cookie)
                return true
            } catch (e: DeadObjectException) {
                Log.w(TAG, "displayFeature service died during setFeature (attempt=$attempt)", e)
                clearIfSame(service.asBinder())
            } catch (e: RemoteException) {
                Log.e(TAG, "setFeature remote error for mode=$mode", e)
                return false
            } catch (e: RuntimeException) {
                Log.e(TAG, "setFeature failed for mode=$mode", e)
                return false
            }
        }
        return false
    }
}
