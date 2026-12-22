package com.rahul.devtoggle

import android.content.Context
import android.net.nsd.NsdManager
import android.net.nsd.NsdServiceInfo
import android.os.Handler
import android.os.Looper
import java.net.NetworkInterface

/**
 * Finds the IP and port this phone uses for wireless debugging. Android picks a new port each
 * time and announces it on the network, so we listen for our own announcement.
 */
class WirelessAddress(context: Context, private val onChange: (String?) -> Unit) {
    private val nsd = context.getSystemService(NsdManager::class.java)
    private val main = Handler(Looper.getMainLooper())
    private var listener: NsdManager.DiscoveryListener? = null

    fun start() {
        if (listener != null) return
        val new = Listener()
        listener = new
        nsd.discoverServices("_adb-tls-connect._tcp", NsdManager.PROTOCOL_DNS_SD, new)
    }

    fun stop() {
        val old = listener ?: return
        listener = null
        try {
            nsd.stopServiceDiscovery(old)
        } catch (_: IllegalArgumentException) {
            // Discovery never started.
        }
        onChange(null)
    }

    private inner class Listener : NsdManager.DiscoveryListener {
        override fun onServiceFound(info: NsdServiceInfo) = resolve(info)
        override fun onServiceLost(info: NsdServiceInfo) = Unit
        override fun onDiscoveryStarted(type: String) = Unit
        override fun onDiscoveryStopped(type: String) = Unit
        override fun onStopDiscoveryFailed(type: String, error: Int) = Unit
        override fun onStartDiscoveryFailed(type: String, error: Int) {
            main.post { if (listener === this) listener = null }
        }

        @Suppress("DEPRECATION") // The replacement needs Android 14.
        private fun resolve(info: NsdServiceInfo) {
            nsd.resolveService(info, object : NsdManager.ResolveListener {
                override fun onResolveFailed(info: NsdServiceInfo, error: Int) {
                    // Only one lookup may run at a time on older versions, so try again shortly.
                    if (error == NsdManager.FAILURE_ALREADY_ACTIVE) {
                        main.postDelayed({ if (listener === this@Listener) resolve(info) }, 500)
                    }
                }

                override fun onServiceResolved(info: NsdServiceInfo) {
                    val host = info.host ?: return
                    // Another phone on the same Wi-Fi may be announcing too.
                    if (NetworkInterface.getByInetAddress(host) == null) return
                    val ip = host.hostAddress ?: return
                    val address = if (':' in ip) "[$ip]:${info.port}" else "$ip:${info.port}"
                    main.post { if (listener === this@Listener) onChange(address) }
                }
            })
        }
    }
}
