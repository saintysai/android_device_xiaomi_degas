/*
 * SPDX-FileCopyrightText: The LineageOS Project
 * SPDX-License-Identifier: Apache-2.0
 */

package com.xiaomi.settings

import android.os.Binder
import android.os.IBinder
import android.os.Looper
import android.os.ServiceManager
import android.util.Log

internal class VendorService(private val name: String) {
    @Volatile private var binder: IBinder? = null

    @Synchronized
    fun get(): IBinder? =
        binder
            ?: runCatching { connect() }
                .onSuccess { binder = it }
                .onFailure { e -> Log.e(TAG, "cannot get $name", e) }
                .getOrNull()

    @Synchronized
    fun drop(stale: IBinder) {
        if (binder === stale) binder = null
    }

    private fun connect(): IBinder? {
        val found =
            ServiceManager.checkService(name)
                ?: if (Looper.myLooper() != Looper.getMainLooper()) {
                    ServiceManager.waitForDeclaredService(name)
                } else {
                    null
                }
                ?: return null
        return Binder.allowBlocking(found).also { live -> live.linkToDeath({ drop(live) }, 0) }
    }

    private companion object {
        const val TAG = "VendorService"
    }
}
