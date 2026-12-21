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

    @Synchronized fun isOpen(): Boolean = owner != null
    @Synchronized fun viewerRequested(): Boolean = request

    /** Return true if a local session will service this request. */
    @Synchronized fun viewer(connected: Boolean): Boolean {
        if (connected != request) {
            request = connected
            signal?.invoke()
        }
        return owner != null
    }

    /** Only the service holding a fresh, explicit local approval may attach. */
    @Synchronized fun attach(identity: Any, notify: () -> Unit): Boolean {
        if (owner != null) return false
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

    @Synchronized fun detach(identity: Any) {
        if (identity !== owner) return
        owner = null
        signal = null
        // Explicit stop consumes current demand. No future approval replays it.
        request = false
    }
}
