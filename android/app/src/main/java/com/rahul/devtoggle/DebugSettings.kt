package com.rahul.devtoggle

import android.Manifest
import android.content.Context
import android.content.pm.PackageManager
import android.database.ContentObserver
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.provider.Settings

/** Reads and writes the three system settings behind the one-tap switch. */
object DebugSettings {
    private const val DEV = Settings.Global.DEVELOPMENT_SETTINGS_ENABLED
    private const val USB = Settings.Global.ADB_ENABLED
    private const val WIFI = "adb_wifi_enabled" // Not a public constant.

    private const val PREFS = "devtoggle"
    private const val PREF_INCLUDE_WIFI = "include_wifi"

    val wifiSupported = Build.VERSION.SDK_INT >= Build.VERSION_CODES.R

    data class State(val dev: Boolean, val usb: Boolean, val wifi: Boolean) {
        /** What the main button and the tile show. Wi-Fi is left out: it can't be on away from Wi-Fi. */
        val on get() = dev && usb
    }

    fun canWrite(context: Context) =
        context.checkSelfPermission(Manifest.permission.WRITE_SECURE_SETTINGS) ==
            PackageManager.PERMISSION_GRANTED

    fun read(context: Context) = State(
        dev = get(context, DEV),
        usb = get(context, USB),
        wifi = wifiSupported && get(context, WIFI),
    )

    fun setAll(context: Context, on: Boolean) {
        if (on) {
            put(context, DEV, true)
            put(context, USB, true)
            if (includeWifi(context)) put(context, WIFI, true)
        } else {
            put(context, WIFI, false)
            put(context, USB, false)
            put(context, DEV, false)
        }
    }

    /** Developer options is the parent of the other two, so turning it off turns off everything. */
    fun setDev(context: Context, on: Boolean) =
        if (on) put(context, DEV, true) else setAll(context, false)

    fun setUsb(context: Context, on: Boolean) {
        if (on) put(context, DEV, true)
        put(context, USB, on)
    }

    fun setWifi(context: Context, on: Boolean) {
        if (on) put(context, DEV, true)
        put(context, WIFI, on)
    }

    fun includeWifi(context: Context) =
        wifiSupported && prefs(context).getBoolean(PREF_INCLUDE_WIFI, true)

    fun setIncludeWifi(context: Context, include: Boolean) =
        prefs(context).edit().putBoolean(PREF_INCLUDE_WIFI, include).apply()

    /** Calls [onChange] on the main thread whenever a setting changes, whoever changed it. */
    fun observe(context: Context, onChange: () -> Unit): ContentObserver {
        val observer = object : ContentObserver(Handler(Looper.getMainLooper())) {
            override fun onChange(selfChange: Boolean) = onChange()
        }
        for (key in listOf(DEV, USB, WIFI)) {
            context.contentResolver.registerContentObserver(
                Settings.Global.getUriFor(key), false, observer
            )
        }
        return observer
    }

    private fun get(context: Context, key: String) = try {
        Settings.Global.getInt(context.contentResolver, key, 0) == 1
    } catch (_: SecurityException) {
        false // Some builds hide non-public keys from apps.
    }

    private fun put(context: Context, key: String, on: Boolean) {
        if (key == WIFI && !wifiSupported) return
        Settings.Global.putInt(context.contentResolver, key, if (on) 1 else 0)
    }

    private fun prefs(context: Context) =
        context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
}
