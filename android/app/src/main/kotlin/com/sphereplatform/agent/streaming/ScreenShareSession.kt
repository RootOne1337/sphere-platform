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
    enum class Mode { ONCE, UNTIL_STOPPED }
    enum class Next { KEEP, SEND, PAUSE, END }

    private var owner: Any? = null
    private var signal: (() -> Unit)? = null
    private var mode = Mode.ONCE
    private var request = false
    private var requestEpoch = 0L
    private var acceptedEpoch = 0L

    @Synchronized fun isOpen(): Boolean = owner != null
    @Synchronized fun pendingRequest(): Long? = if (request) requestEpoch else null

    /** Return true if a local session will service this request. */
    @Synchronized fun viewer(connected: Boolean): Boolean {
        if (connected != request) {
            request = connected
            requestEpoch++
            signal?.invoke()
        }
        return owner != null
    }

    /** A one-off approval cannot be reused after a viewer leaves or is replaced. */
    @Synchronized fun attach(
        identity: Any,
        grant: Mode,
        forRequest: Long?,
        notify: () -> Unit,
    ): Boolean {
        if (owner != null) return false
        if (grant == Mode.ONCE && (!request || forRequest != requestEpoch)) return false
        mode = grant
        acceptedEpoch = requestEpoch
        signal = notify
        owner = identity
        return true
    }

    @Synchronized fun next(identity: Any, sending: Boolean): Next = when {
        identity !== owner -> Next.END
        mode == Mode.ONCE && (!request || requestEpoch != acceptedEpoch) -> Next.END
        request && !sending -> Next.SEND
        !request && sending -> Next.PAUSE
        else -> Next.KEEP
    }

    @Synchronized fun detach(identity: Any) {
        if (identity !== owner) return
        owner = null
        signal = null
        // Explicit stop consumes current demand. No future approval replays it.
        if (request) {
            request = false
            requestEpoch++
        }
    }
}
