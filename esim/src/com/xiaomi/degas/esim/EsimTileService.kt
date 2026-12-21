/*
 * SPDX-FileCopyrightText: The LineageOS Project
 * SPDX-License-Identifier: Apache-2.0
 */

package com.xiaomi.degas.esim

import android.app.AlertDialog
import android.os.Handler
import android.os.Looper
import android.service.quicksettings.Tile
import android.service.quicksettings.TileService
import android.widget.Toast

class EsimTileService : TileService() {
    private val controller by lazy { EsimController.getInstance(this) }
    private val mainHandler = Handler(Looper.getMainLooper())
    private val refreshRunnable = Runnable { refresh() }

    override fun onStartListening() {
        refresh()
    }

    override fun onStopListening() {
        mainHandler.removeCallbacks(refreshRunnable)
    }

    override fun onClick() {
        val toEsim = !controller.isEsimEnabled()
        if (!toEsim && controller.hasActiveEsimProfile()) {
            showDialog(
                AlertDialog.Builder(this)
                    .setTitle(R.string.esim_warning_title)
                    .setMessage(R.string.esim_warning_message)
                    .setPositiveButton(android.R.string.ok, null)
                    .create()
            )
            return
        }

        showDialog(
            AlertDialog.Builder(this)
                .setMessage(if (toEsim) R.string.esim_dialog_to_esim else R.string.esim_dialog_to_card)
                .setNegativeButton(android.R.string.cancel, null)
                .setPositiveButton(android.R.string.ok) { _, _ ->
                    if (!controller.setEsimEnabled(toEsim)) {
                        Toast.makeText(this, R.string.esim_switch_failed, Toast.LENGTH_SHORT).show()
                    }
                    mainHandler.removeCallbacks(refreshRunnable)
                    mainHandler.postDelayed(refreshRunnable, REFRESH_DELAY_MS)
                    mainHandler.postDelayed(refreshRunnable, REFRESH_RETRY_DELAY_MS)
                }
                .create()
        )
    }

    private fun refresh() {
        val tile = qsTile ?: return
        if (!controller.isServiceAvailable()) {
            tile.state = Tile.STATE_UNAVAILABLE
            tile.subtitle = getString(R.string.esim_tile_card)
            tile.updateTile()
            return
        }
        val esim = controller.isEsimEnabled()
        tile.state = if (esim) Tile.STATE_ACTIVE else Tile.STATE_INACTIVE
        tile.subtitle = getString(if (esim) R.string.esim_tile_esim else R.string.esim_tile_card)
        tile.updateTile()
    }

    companion object {
        private const val REFRESH_DELAY_MS = 3_000L
        private const val REFRESH_RETRY_DELAY_MS = 6_000L
    }
}
