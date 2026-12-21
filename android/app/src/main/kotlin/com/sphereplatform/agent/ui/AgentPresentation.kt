package com.sphereplatform.agent.ui

import java.net.URI

/** No enrollment keys, credentials, query strings, paths or device IDs belong on the dashboard. */
internal fun endpointLabel(url: String): String? = runCatching {
    val endpoint = URI(url)
    if (endpoint.scheme !in setOf("https", "http", "ws", "wss")) return null
    val host = endpoint.host ?: return null
    if (endpoint.port > 0) "$host:${endpoint.port}" else host
}.getOrNull()

internal enum class LinkHealth { STARTING, ONLINE, OFFLINE, STOPPED }

/** Close an enrolled dashboard when the user leaves, preserving settings and consent round trips. */
internal class DashboardExit {
    private var leaving = false
    private var awaitingResult = false
    fun resumed() {
        leaving = false
        awaitingResult = false
    }
    fun userLeft() { leaving = true }
    fun external(launch: () -> Unit) {
        awaitingResult = true
        try {
            launch()
        } catch (failure: RuntimeException) {
            awaitingResult = false
            throw failure
        }
    }
    fun release(rotating: Boolean) = leaving && !rotating && !awaitingResult
}

internal enum class TunnelHealth { UNKNOWN, DISCONNECTED, NO_CONSENT, PENDING, PROTECTED, PAUSED, UNCONFIRMED }

/** Only authenticated sessions count as online. A started service is a separate signal. */
internal fun linkHealth(running: Boolean, authenticated: Boolean, elapsedMs: Long): LinkHealth = when {
    running && authenticated -> LinkHealth.ONLINE
    elapsedMs < 8_000L -> LinkHealth.STARTING
    running -> LinkHealth.OFFLINE
    else -> LinkHealth.STOPPED
}

/** Android consent, an open interface and a recent peer handshake are different things. */
internal fun tunnelHealth(phase: String?, handshakeSeconds: Long?, sampledAtMs: Long?, nowMs: Long,
    retainedState: Boolean = false): TunnelHealth =
    when (phase) {
        "IDLE", "DISCONNECTED_CONFIRMED" -> TunnelHealth.DISCONNECTED
        "CONSENT_REQUIRED" -> TunnelHealth.NO_CONSENT
        "APPLYING", "TRANSPORT_READY", "AWAITING_HANDSHAKE" -> TunnelHealth.PENDING
        "PAUSED_GUARD_HELD" -> TunnelHealth.PAUSED
        "HANDSHAKE_CONFIRMED" -> if (
            handshakeSeconds != null && handshakeSeconds > 0 && sampledAtMs != null &&
            sampledAtMs in (nowMs - 15_000L)..nowMs &&
            handshakeSeconds in (nowMs / 1000 - 180L)..(nowMs / 1000)
        ) TunnelHealth.PROTECTED else TunnelHealth.UNKNOWN
        "STATUS_UNKNOWN", null -> if (retainedState) TunnelHealth.UNCONFIRMED else TunnelHealth.UNKNOWN
        else -> TunnelHealth.UNCONFIRMED
    }

internal fun deviceLabel(manufacturer: String?, model: String?): String? {
    fun clean(value: String?) = value?.trim()?.takeUnless { it.isBlank() || it.equals("unknown", true) }
    val brand = clean(manufacturer)
    val product = clean(model) ?: return brand
    return if (brand == null || product.startsWith(brand, ignoreCase = true)) product else "$brand $product"
}
