package com.sphereplatform.agent.streaming

import javax.inject.Inject
import javax.inject.Singleton

/**
 * Demand is scoped to an authenticated management connection. Only the local
 * projection service can attach after a system grant. The controller stores no
 * grant data and owns no Android objects after detach. Callbacks only post work.
 */
@Singleton
class ScreenShareSession @Inject constructor() {
    enum class Next { KEEP, SEND, PAUSE, END }

    private var owner: Any? = null
    private var signal: (() -> Unit)? = null
    private var request = false
    private var generation = 0L
    private var pending = false

    /** A local request may service only the currently connected viewer. */
    @Synchronized fun reserveRequest(): Long? {
        if (owner != null || !request || pending) return null
        pending = true
        return generation
    }

    @Synchronized fun awaiting(id: Long): Boolean =
        pending && id == generation && request && owner == null

    @Synchronized fun cancelRequest(id: Long): Boolean {
        if (!awaiting(id)) return false
        pending = false
        ++generation
        return true
    }

    @Synchronized fun cancelPending() {
        ++generation
        pending = false
    }

    @Synchronized fun isOpen(): Boolean = owner != null
    @Synchronized fun viewerRequested(): Boolean = request

    /** Return true if a local session will service this request. */
    @Synchronized fun viewer(connected: Boolean): Boolean {
        if (connected != request) {
            cancelPending()
            request = connected
            signal?.invoke()
        }
        return owner != null
    }

    /** Only the service holding a fresh, explicit local approval may attach. */
    @Synchronized fun attach(identity: Any, requestId: Long? = null, notify: () -> Unit): Boolean {
        if (owner != null || (requestId != null && !awaiting(requestId))) return false
        cancelPending()
        signal = notify
        owner = identity
        return true
    }

    @Synchronized fun next(identity: Any, sending: Boolean): Next = when {
        identity !== owner -> Next.END
        request && !sending -> Next.SEND
        !request && sending -> Next.PAUSE
        else -> Next.KEEP
    }

    /** Return the service to idle without consuming a concurrent reconnect. */
    @Synchronized fun releaseIfIdle(identity: Any): Boolean {
        if (owner !== identity || request) return false
        owner = null
        signal = null
        return true
    }

    @Synchronized fun detach(identity: Any) {
        if (identity !== owner) return
        owner = null
        signal = null
        // Explicit stop consumes current demand. No future approval replays it.
        request = false
    }
}
