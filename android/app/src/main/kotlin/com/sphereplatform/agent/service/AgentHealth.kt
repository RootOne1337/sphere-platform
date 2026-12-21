package com.sphereplatform.agent.service

import java.util.concurrent.TimeUnit
import java.util.ArrayDeque
import javax.inject.Inject
import javax.inject.Singleton

internal fun monotonicMs() = TimeUnit.NANOSECONDS.toMillis(System.nanoTime())

/** Small process-local history. No context, network requests, raw payloads or additional timers. */
@Singleton
class AgentHealth @Inject constructor() {
    enum class Event {
        START, AUTHENTICATED, LOST, STOP, CAPTURE_READY, CAPTURE_ON, CAPTURE_PAUSED, CAPTURE_OFF, CAPTURE_FAILED,
    }
    data class Entry(val event: Event, val timeMs: Long)
    data class Stats(
        val serviceMs: Long?,
        val connectedMs: Long?,
        val pingAgeMs: Long?,
        val connections: Int,
        val entries: List<Entry>,
    )

    private var started: Long? = null
    private var online: Long? = null
    private var ping: Long? = null
    private var connections = 0
    private val entries = ArrayDeque<Entry>(8)

    @Synchronized
    fun mark(event: Event, elapsed: Long = monotonicMs(), at: Long = System.currentTimeMillis()) {
        when (event) {
            Event.START -> {
                if (started != null) return
                started = elapsed
            }
            Event.AUTHENTICATED -> {
                online = elapsed
                ping = null
                connections++
            }
            Event.LOST, Event.STOP -> {
                // Both onClosing and onClosed may be delivered for one WebSocket.
                if (event == Event.LOST && online == null) return
                if (event == Event.STOP) started = null
                online = null
                ping = null
            }
            else -> Unit
        }
        if (entries.size == 8) entries.removeFirst()
        entries.addLast(Entry(event, at))
    }

    @Synchronized
    fun pingReceived(elapsed: Long = monotonicMs()) {
        if (online != null) ping = elapsed
    }

    @Synchronized
    fun snapshot(elapsed: Long = monotonicMs()): Stats {
        fun age(value: Long?) = value?.let { (elapsed - it).coerceAtLeast(0L) }
        return Stats(age(started), age(online), age(ping), connections, entries.toList().asReversed())
    }
}
