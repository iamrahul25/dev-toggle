package com.rahul.devtoggle

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent

/**
 * Lets app.py turn debugging off. Some makers ignore setting changes sent straight from adb, but
 * accept them from this app. The manifest limits senders to adb and the system, and this can only
 * turn things off.
 */
class TurnOffReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        if (DebugSettings.canWrite(context)) DebugSettings.setAll(context, false)
    }
}
