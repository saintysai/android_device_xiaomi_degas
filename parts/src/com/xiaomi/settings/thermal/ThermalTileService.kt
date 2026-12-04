/*
 * SPDX-FileCopyrightText: The LineageOS Project
 * SPDX-License-Identifier: Apache-2.0
 */

package com.xiaomi.settings.thermal

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.service.quicksettings.Tile
import android.service.quicksettings.TileService
import android.util.Log
import com.xiaomi.settings.R

class ThermalTileService : TileService() {
    private var stateReceiverRegistered = false

    private val stateReceiver =
        object : BroadcastReceiver() {
            override fun onReceive(context: Context, intent: Intent) {
                updateTile()
            }
        }

    override fun onTileAdded() {
        super.onTileAdded()
        updateTile()
    }

    override fun onStartListening() {
        super.onStartListening()
        registerStateReceiver()
        updateTile()
    }

    override fun onStopListening() {
        unregisterStateReceiver()
        super.onStopListening()
    }

    override fun onDestroy() {
        unregisterStateReceiver()
        super.onDestroy()
    }

    override fun onClick() {
        super.onClick()
        if (!ThermalController.isSupported()) {
            updateTile()
            return
        }
        val current = ThermalController.getSelectedProfile(this)
        val next = ThermalProfile.nextGlobal(current)
        ThermalController.setSelectedProfile(this, next)
        updateTile()
    }

    private fun registerStateReceiver() {
        if (stateReceiverRegistered) return
        val filter =
            IntentFilter().apply {
                addAction(ThermalController.ACTION_CONFIG_CHANGED)
                addAction(Intent.ACTION_BATTERY_CHANGED)
            }
        runCatching {
            registerReceiver(stateReceiver, filter, Context.RECEIVER_NOT_EXPORTED)
            stateReceiverRegistered = true
        }.onFailure { e -> Log.w(TAG, "failed to register tile state receiver", e) }
    }

    private fun unregisterStateReceiver() {
        if (!stateReceiverRegistered) return
        runCatching { unregisterReceiver(stateReceiver) }
            .onFailure { e -> Log.w(TAG, "failed to unregister tile state receiver", e) }
        stateReceiverRegistered = false
    }

    private fun updateTile() {
        val tile = qsTile ?: return
        val label = getString(R.string.thermal_tile_label)
        tile.label = label
        if (!ThermalController.isSupported()) {
            tile.state = Tile.STATE_UNAVAILABLE
            tile.subtitle = null
            tile.contentDescription = label
            tile.updateTile()
            return
        }
        val subtitle: String
        if (ThermalController.isChargingOverrideActive(this)) {
            tile.state = Tile.STATE_ACTIVE
            subtitle = getString(R.string.thermal_tile_charging_override)
        } else {
            val profile = ThermalController.getSelectedProfile(this)
            tile.state =
                if (profile == ThermalController.DEFAULT_BASELINE_PROFILE) {
                    Tile.STATE_INACTIVE
                } else {
                    Tile.STATE_ACTIVE
                }
            subtitle = getString(profile.labelRes)
        }
        tile.subtitle = subtitle
        tile.contentDescription = "$label, $subtitle"
        tile.updateTile()
    }

    companion object {
        private const val TAG = "ThermalTileService"
    }
}
