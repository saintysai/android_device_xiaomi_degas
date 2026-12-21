/*
 * SPDX-FileCopyrightText: The LineageOS Project
 * SPDX-License-Identifier: Apache-2.0
 */

package com.xiaomi.degas.esim

import android.content.Context
import android.os.IBinder
import android.os.Parcel
import android.os.RemoteException
import android.os.ServiceManager
import android.telephony.SubscriptionManager
import android.telephony.TelephonyManager
import android.util.Log
import java.util.concurrent.atomic.AtomicInteger

class EsimController private constructor(private val context: Context) {
    private val serial = AtomicInteger(1)

    fun isServiceAvailable(): Boolean = ServiceManager.checkService(MTK_RADIO_EX_MODEM_SLOT2) != null

    fun hasActiveEsimProfile(): Boolean {
        val subscriptionManager =
            context.getSystemService(SubscriptionManager::class.java) ?: return false
        return runCatching {
                subscriptionManager.activeSubscriptionInfoList.orEmpty().any { it.isEmbedded }
            }
            .onFailure { Log.e(TAG, "Failed to query active eSIM profiles", it) }
            .getOrDefault(false)
    }

    fun isEsimEnabled(): Boolean {
        val telephonyManager =
            context.getSystemService(TelephonyManager::class.java) ?: return false
        val slots =
            runCatching { telephonyManager.uiccSlotsInfo }
                .onFailure { Log.e(TAG, "Failed to query UICC slots info", it) }
                .getOrNull() ?: return false
        val slot = slots.getOrNull(ESIM_SLOT_INDEX)
        return (slot != null && slot.getIsEuicc()) || slots.any { it.getIsEuicc() }
    }

    fun setEsimEnabled(enabled: Boolean): Boolean {
        val binder = ServiceManager.checkService(MTK_RADIO_EX_MODEM_SLOT2)
        if (binder == null) {
            Log.e(TAG, "Radio service unavailable: $MTK_RADIO_EX_MODEM_SLOT2")
            return false
        }

        val data = Parcel.obtain()
        return try {
            data.writeInterfaceToken(MTK_RADIO_EX_MODEM_DESCRIPTOR)
            data.writeInt(serial.getAndIncrement())
            data.writeStringArray(arrayOf(MIPC_SET_ESIM_STATE, if (enabled) "1" else "0"))
            data.writeInt(0)
            binder.transact(TRANSACTION_SEND_REQUEST_STRINGS, data, null, IBinder.FLAG_ONEWAY)
            Log.i(TAG, "Sent $MIPC_SET_ESIM_STATE=${if (enabled) "1" else "0"} to slot2")
            true
        } catch (e: RemoteException) {
            Log.e(TAG, "Failed to switch SIM 2 mux to ${if (enabled) "eSIM" else "pSIM2"}", e)
            false
        } catch (e: RuntimeException) {
            Log.e(TAG, "Failed to switch SIM 2 mux to ${if (enabled) "eSIM" else "pSIM2"}", e)
            false
        } finally {
            data.recycle()
        }
    }

    companion object {
        private const val TAG = "DegasEsimController"
        private const val ESIM_SLOT_INDEX = 1
        private const val MTK_RADIO_EX_MODEM_DESCRIPTOR =
            "vendor.mediatek.hardware.mtkradioex.modem.IMtkRadioExModem"
        private const val MTK_RADIO_EX_MODEM_SLOT2 = "$MTK_RADIO_EX_MODEM_DESCRIPTOR/slot2"
        private const val TRANSACTION_SEND_REQUEST_STRINGS = IBinder.FIRST_CALL_TRANSACTION + 10
        private const val MIPC_SET_ESIM_STATE = "MIPC_SET_ESIM_STATE"

        @Volatile private var instance: EsimController? = null

        fun getInstance(context: Context): EsimController =
            instance
                ?: synchronized(this) {
                    instance ?: EsimController(context.applicationContext).also { instance = it }
                }
    }
}
