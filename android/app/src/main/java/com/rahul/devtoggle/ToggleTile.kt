package com.rahul.devtoggle

import android.annotation.SuppressLint
import android.app.PendingIntent
import android.content.Intent
import android.database.ContentObserver
import android.os.Build
import android.service.quicksettings.Tile
import android.service.quicksettings.TileService

/** Quick Settings tile: the same one-tap switch without opening the app. */
class ToggleTile : TileService() {
    private var observer: ContentObserver? = null

    override fun onStartListening() {
        observer = DebugSettings.observe(this, ::render)
        render()
    }

    override fun onStopListening() {
        observer?.let(contentResolver::unregisterContentObserver)
        observer = null
    }

    override fun onClick() {
        when {
            !DebugSettings.canWrite(this) -> openApp()
            // Don't let someone holding a locked phone turn debugging on.
            isLocked -> unlockAndRun(::toggle)
            else -> toggle()
        }
    }

    private fun toggle() {
        DebugSettings.setAll(this, !DebugSettings.read(this).on)
        render()
    }

    private fun render() {
        val tile = qsTile ?: return
        val state = DebugSettings.read(this)
        tile.state = if (state.on) Tile.STATE_ACTIVE else Tile.STATE_INACTIVE
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            tile.subtitle = getString(
                when {
                    !DebugSettings.canWrite(this) -> R.string.tile_setup
                    !state.on -> R.string.tile_off
                    state.wifi -> R.string.tile_usb_wifi
                    else -> R.string.tile_usb
                }
            )
        }
        tile.updateTile()
    }

    @SuppressLint("StartActivityAndCollapseDeprecated")
    private fun openApp() {
        val intent = Intent(this, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.UPSIDE_DOWN_CAKE) {
            startActivityAndCollapse(
                PendingIntent.getActivity(this, 0, intent, PendingIntent.FLAG_IMMUTABLE)
            )
        } else {
            @Suppress("DEPRECATION")
            startActivityAndCollapse(intent)
        }
    }
}
