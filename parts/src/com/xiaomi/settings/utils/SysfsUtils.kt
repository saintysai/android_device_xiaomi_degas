// SPDX-FileCopyrightText: The LineageOS Project
// SPDX-License-Identifier: Apache-2.0

package com.xiaomi.settings.utils

import android.util.Log
import java.io.File
import java.io.IOException

object SysfsUtils {
    private const val TAG = "SysfsUtils"

    fun exists(path: String): Boolean =
        try {
            File(path).exists()
        } catch (e: SecurityException) {
            Log.e(TAG, "Permission denied checking $path", e)
            false
        }

    fun readLine(path: String): String? =
        try {
            File(path).bufferedReader().use { it.readLine()?.trim() }
        } catch (e: IOException) {
            Log.e(TAG, "Failed to read $path", e)
            null
        } catch (e: SecurityException) {
            Log.e(TAG, "Permission denied reading $path", e)
            null
        }

    fun readInt(path: String): Int? = readLine(path)?.toIntOrNull()

    fun writeLine(path: String, value: String): Boolean =
        try {
            File(path).bufferedWriter().use { writer ->
                writer.write(value)
                writer.flush()
            }
            true
        } catch (e: IOException) {
            Log.e(TAG, "Failed to write '$value' to $path", e)
            false
        } catch (e: SecurityException) {
            Log.e(TAG, "Permission denied writing '$value' to $path", e)
            false
        }

    fun writeInt(path: String, value: Int): Boolean = writeLine(path, value.toString())
}
