package com.rahul.devtoggle

import android.app.Activity
import android.app.StatusBarManager
import android.content.ActivityNotFoundException
import android.content.ClipData
import android.content.ClipboardManager
import android.content.ComponentName
import android.content.Intent
import android.database.ContentObserver
import android.graphics.drawable.Icon
import android.os.Build
import android.os.Bundle
import android.provider.Settings
import android.service.quicksettings.TileService
import android.view.View
import android.view.WindowInsets
import android.widget.Button
import android.widget.CheckBox
import android.widget.CompoundButton
import android.widget.ImageButton
import android.widget.Switch
import android.widget.TextView
import android.widget.Toast

@Suppress("UseSwitchCompatOrMaterialCode") // No AndroidX here, which keeps the APK tiny.
class MainActivity : Activity() {
    private lateinit var power: ImageButton
    private lateinit var status: TextView
    private lateinit var devSwitch: Switch
    private lateinit var usbSwitch: Switch
    private lateinit var wifiSwitch: Switch
    private lateinit var address: TextView
    private lateinit var wireless: WirelessAddress
    private var observer: ContentObserver? = null

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(R.layout.main)
        padForSystemBars(findViewById(R.id.root))

        power = findViewById(R.id.power)
        status = findViewById(R.id.status)
        devSwitch = findViewById(R.id.dev_switch)
        usbSwitch = findViewById(R.id.usb_switch)
        wifiSwitch = findViewById(R.id.wifi_switch)
        address = findViewById(R.id.address)
        wireless = WirelessAddress(this) {
            address.text = it ?: getString(R.string.address_waiting)
        }

        power.setOnClickListener { change { DebugSettings.setAll(this, !DebugSettings.read(this).on) } }
        onUserToggle(devSwitch) { DebugSettings.setDev(this, it) }
        onUserToggle(usbSwitch) { DebugSettings.setUsb(this, it) }
        onUserToggle(wifiSwitch) { DebugSettings.setWifi(this, it) }

        findViewById<CheckBox>(R.id.include_wifi).apply {
            isChecked = DebugSettings.includeWifi(context)
            setOnCheckedChangeListener { _, checked -> DebugSettings.setIncludeWifi(context, checked) }
        }
        findViewById<Button>(R.id.pair).setOnClickListener { openPairing() }
        findViewById<Button>(R.id.copy_command).setOnClickListener { copyCommand() }
        findViewById<Button>(R.id.add_tile).apply {
            visibility = visibleIf(Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU)
            setOnClickListener { addTile() }
        }
        val wifiVisibility = visibleIf(DebugSettings.wifiSupported)
        for (id in listOf(R.id.wifi_switch, R.id.include_wifi, R.id.wireless_card)) {
            findViewById<View>(id).visibility = wifiVisibility
        }
    }

    override fun onStart() {
        super.onStart()
        observer = DebugSettings.observe(this, ::render)
        render()
    }

    override fun onStop() {
        observer?.let(contentResolver::unregisterContentObserver)
        observer = null
        wireless.stop()
        super.onStop()
    }

    private fun render() {
        val ready = DebugSettings.canWrite(this)
        val state = DebugSettings.read(this)

        findViewById<View>(R.id.setup_card).visibility = visibleIf(!ready)
        power.isEnabled = ready
        power.isActivated = state.on
        power.contentDescription = getString(if (state.on) R.string.turn_off else R.string.turn_on)
        status.setText(
            when {
                !ready -> R.string.status_setup
                state.on -> R.string.status_on
                else -> R.string.status_off
            }
        )
        show(devSwitch, state.dev, ready)
        show(usbSwitch, state.usb, ready)
        show(wifiSwitch, state.wifi, ready)

        address.visibility = visibleIf(state.wifi)
        if (state.wifi) wireless.start() else wireless.stop()
    }

    private fun show(switch: Switch, on: Boolean, enabled: Boolean) {
        switch.isChecked = on
        switch.isEnabled = enabled
    }

    /** Ignores changes made by [render]: only a finger press counts. */
    private fun onUserToggle(switch: CompoundButton, action: (Boolean) -> Unit) =
        switch.setOnClickListener { change { action(switch.isChecked) } }

    private fun change(action: () -> Unit) {
        try {
            action()
        } catch (e: SecurityException) {
            // The permission was taken away, or this phone's maker blocks the change.
            toast(getString(R.string.blocked, e.message))
        }
        render()
    }

    /**
     * Only the system may accept a pairing, so this opens Android's own Wireless debugging page,
     * which has "Pair device with QR code".
     */
    private fun openPairing() {
        if (DebugSettings.canWrite(this)) change { DebugSettings.setWifi(this, true) }
        val settings = "com.android.settings"
        val direct = Intent(TileService.ACTION_QS_TILE_PREFERENCES)
            .setPackage(settings)
            .putExtra(
                Intent.EXTRA_COMPONENT_NAME,
                ComponentName(settings, "$settings.development.qstile.DevelopmentTiles\$WirelessDebugging")
            )
        val developerOptions = Intent(Settings.ACTION_APPLICATION_DEVELOPMENT_SETTINGS)
            .putExtra(":settings:fragment_args_key", "toggle_adb_wireless")
        for (intent in listOf(direct, developerOptions)) {
            try {
                startActivity(intent)
                toast(getString(R.string.pair_hint))
                return
            } catch (_: ActivityNotFoundException) {
            } catch (_: SecurityException) {
            }
        }
        toast(getString(R.string.pair_unavailable))
    }

    private fun copyCommand() {
        getSystemService(ClipboardManager::class.java)
            .setPrimaryClip(ClipData.newPlainText("adb", getString(R.string.setup_command)))
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.TIRAMISU) toast(getString(R.string.copied))
    }

    private fun addTile() {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.TIRAMISU) return
        getSystemService(StatusBarManager::class.java).requestAddTileService(
            ComponentName(this, ToggleTile::class.java),
            getString(R.string.tile_label),
            Icon.createWithResource(this, R.drawable.ic_power),
            mainExecutor
        ) { result ->
            if (result == StatusBarManager.TILE_ADD_REQUEST_RESULT_TILE_ALREADY_ADDED) {
                toast(getString(R.string.tile_already))
            }
        }
    }

    private fun padForSystemBars(root: View) {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.R) return
        root.setOnApplyWindowInsetsListener { view, insets ->
            val bars = insets.getInsets(
                WindowInsets.Type.systemBars() or WindowInsets.Type.displayCutout()
            )
            view.setPadding(bars.left, bars.top, bars.right, bars.bottom)
            WindowInsets.CONSUMED
        }
    }

    private fun visibleIf(show: Boolean) = if (show) View.VISIBLE else View.GONE

    private fun toast(text: String) = Toast.makeText(this, text, Toast.LENGTH_LONG).show()
}
