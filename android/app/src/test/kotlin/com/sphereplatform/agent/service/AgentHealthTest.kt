package com.sphereplatform.agent.service

import com.sphereplatform.agent.service.AgentHealth.Event
import org.junit.Assert.*
import org.junit.Test

class AgentHealthTest {
    @Test fun timingUsesMonotonicAgeAndRepeatedCallbacksDoNotCountAsReconnects() {
        val health = AgentHealth()
        health.mark(Event.START, 100, 800)
        health.mark(Event.AUTHENTICATED, 200, 830)
        health.pingReceived(220)
        with(health.snapshot(250)) {
            assertEquals(150L, serviceMs)
            assertEquals(50L, connectedMs)
            assertEquals(30L, pingAgeMs)
        }
        health.mark(Event.LOST, 270, 840)
        health.mark(Event.LOST, 275, 850)
        health.pingReceived(276)
        with(health.snapshot(280)) {
            assertNull(connectedMs)
            assertNull(pingAgeMs)
            assertEquals(3, entries.size)
        }
        health.mark(Event.AUTHENTICATED, 300, 900)
        health.mark(Event.STOP, 380, 990)
        with(health.snapshot(400)) {
            assertNull(serviceMs)
            assertEquals(2, connections)
            assertEquals(Event.STOP, entries.first().event)
        }
    }

    @Test fun onlyEightRecentTransitionsAreRetained() {
        val health = AgentHealth()
        repeat(30) { health.mark(Event.AUTHENTICATED, it.toLong(), it.toLong()) }
        assertEquals((29L downTo 22L).toList(), health.snapshot(300).entries.map { it.timeMs })
    }
}
