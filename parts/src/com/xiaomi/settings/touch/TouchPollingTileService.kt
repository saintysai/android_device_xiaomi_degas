/*
 * SPDX-FileCopyrightText: The LineageOS Project
 * SPDX-License-Identifier: Apache-2.0
 */

package com.xiaomi.settings.touch

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.service.quicksettings.Tile
import android.service.quicksettings.TileService
import android.util.Log
import com.xiaomi.settings.R

class TouchPollingTileService : TileService() {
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
        val next = !TouchPollingController.isEnabled(this)
        TouchPollingController.setEnabled(this, next)
        updateTile()
    }

    private fun registerStateReceiver() {
        if (stateReceiverRegistered) return
        runCatching {
            registerReceiver(
                stateReceiver,
                IntentFilter(TouchPollingController.ACTION_POLLING_CHANGED),
                Context.RECEIVER_NOT_EXPORTED,
            )
            stateReceiverRegistered = true
        }.onFailure { e -> Log.w(TAG, "failed to register polling tile receiver", e) }
    }

    private fun unregisterStateReceiver() {
        if (!stateReceiverRegistered) return
        runCatching { unregisterReceiver(stateReceiver) }
            .onFailure { e -> Log.w(TAG, "failed to unregister polling tile receiver", e) }
        stateReceiverRegistered = false
    }

    private fun updateTile() {
        val tile = qsTile ?: return
        val enabled = TouchPollingController.isEnabled(this)
        val label = getString(R.string.touch_polling_tile_label)
        val subtitle =
            getString(
                if (enabled) R.string.touch_polling_state_high
                else R.string.touch_polling_state_standard
            )
        tile.label = label
        tile.state = if (enabled) Tile.STATE_ACTIVE else Tile.STATE_INACTIVE
        tile.subtitle = subtitle
        tile.contentDescription = "$label, $subtitle"
        tile.updateTile()
    }

    companion object {
        private const val TAG = "TouchPollingTileService"
    }
}
