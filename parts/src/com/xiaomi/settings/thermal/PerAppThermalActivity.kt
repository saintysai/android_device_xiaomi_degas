/*
 * SPDX-FileCopyrightText: The LineageOS Project
 * SPDX-License-Identifier: Apache-2.0
 */

package com.xiaomi.settings.thermal

import com.xiaomi.settings.SingleFragmentActivity

class PerAppThermalActivity : SingleFragmentActivity() {
    override fun createFragment() = PerAppThermalFragment()
}
