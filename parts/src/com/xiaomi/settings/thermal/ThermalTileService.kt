/*
 * SPDX-FileCopyrightText: The LineageOS Project
 * SPDX-License-Identifier: Apache-2.0
 */

package com.xiaomi.settings.thermal

import android.service.quicksettings.Tile
import android.service.quicksettings.TileService
import com.xiaomi.settings.R
import com.xiaomi.settings.thermal.ThermalController.ThermalProfile

class ThermalTileService : TileService() {

    override fun onTileAdded() {
        super.onTileAdded()
        updateTile()
    }

    override fun onStartListening() {
        super.onStartListening()
        updateTile()
    }

    override fun onClick() {
        super.onClick()
        if (!ThermalController.isSupported()) return
        val current = ThermalController.getSelectedProfile(this)
        val next = ThermalProfile.nextGlobal(current)
        ThermalController.setSelectedProfile(this, next)
        updateTile()
    }

    private fun updateTile() {
        val tile = qsTile ?: return
        if (!ThermalController.isSupported()) {
            tile.state = Tile.STATE_UNAVAILABLE
            tile.subtitle = null
            tile.updateTile()
            return
        }
        val chargingOverride =
            ThermalController.isSmartChargingThermalEnabled(this) &&
                ThermalController.isActivelyCharging(this)
        if (chargingOverride) {
            tile.state = Tile.STATE_ACTIVE
            tile.subtitle = getString(R.string.thermal_tile_charging_override)
        } else {
            val profile = ThermalController.getSelectedProfile(this)
            tile.state =
                if (profile == ThermalController.DEFAULT_BASELINE_PROFILE) {
                    Tile.STATE_INACTIVE
                } else {
                    Tile.STATE_ACTIVE
                }
            tile.subtitle = getString(profile.labelRes)
        }
        tile.updateTile()
    }
}
