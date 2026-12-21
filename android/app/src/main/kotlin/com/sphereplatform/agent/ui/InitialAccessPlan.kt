package com.sphereplatform.agent.ui

/** Activity-scoped progress only. A completed step never represents a saved Android grant. */
internal class InitialAccessPlan {
    enum class Step { NOTIFICATIONS, VPN, CONTROL, SCREEN, COMPLETE }

    private var cursor = 0
    var pending: Step? = null
        private set

    /** A single in-flight prompt, including across configuration changes. */
    fun next(
        needsNotifications: Boolean,
        needsVpn: Boolean,
        mayRequestScreen: Boolean,
        connected: Boolean,
    ): Step? {
        if (pending != null) return null
        if (!connected) cursor = Step.COMPLETE.ordinal
        while (cursor < Step.COMPLETE.ordinal) {
            val step = Step.entries[cursor++]
            val needed = when (step) {
                Step.NOTIFICATIONS -> needsNotifications
                Step.VPN -> needsVpn
                Step.CONTROL -> true
                Step.SCREEN -> mayRequestScreen
                Step.COMPLETE -> false
            }
            if (needed) return step.also { pending = it }
        }
        return Step.COMPLETE.also { pending = it }
    }

    fun resolved(step: Step): Boolean {
        if (pending != step || step == Step.COMPLETE) return false
        pending = null
        return true
    }

    companion object {
        fun eligible(launcher: Boolean, fresh: Boolean, offered: Boolean, sharing: Boolean): Boolean =
            launcher && fresh && !offered && !sharing
    }
}
