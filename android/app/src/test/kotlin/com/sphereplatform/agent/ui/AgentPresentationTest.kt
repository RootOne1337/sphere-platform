package com.sphereplatform.agent.ui

import org.junit.Assert.*
import org.junit.Test

class AgentPresentationTest {
    @Test fun homeReleasesTheDashboardWithoutBreakingConsentOrRotation() {
        val exit = DashboardExit()
        assertFalse(exit.release(rotating = false))
        exit.userLeft()
        assertTrue(exit.release(rotating = false))
        assertFalse(exit.release(rotating = true))
        exit.resumed()
        exit.external { exit.userLeft() }
        assertFalse(exit.release(rotating = false))
        exit.resumed()
        assertFalse(exit.release(rotating = false))
        exit.userLeft()
        assertTrue(exit.release(rotating = false))
    }

    @Test fun failedSettingsLaunchDoesNotPinTheDashboard() {
        val exit = DashboardExit()
        assertTrue(runCatching { exit.external { throw IllegalStateException() } }.isFailure)
        exit.userLeft()
        assertTrue(exit.release(rotating = false))
    }

    @Test fun onlyUsefulModelInformationIsShown() {
        assertEquals("Pixel 9", deviceLabel("unknown", "Pixel 9"))
        assertEquals("Xiaomi 123", deviceLabel("Xiaomi", "123"))
        assertEquals("Samsung A1", deviceLabel("samsung", "Samsung A1"))
        assertNull(deviceLabel(null, " UNKNOWN "))
        assertEquals("100:00:00", duration(360_000_000))
        assertEquals("—", duration(null))
    }

    @Test fun connectionRequiresTheServiceAndAnAuthenticatedSocket() {
        assertEquals(LinkHealth.STARTING, linkHealth(true, false, 7999))
        assertEquals(LinkHealth.OFFLINE, linkHealth(true, false, 8000))
        assertEquals(LinkHealth.STOPPED, linkHealth(false, true, 8000))
        assertEquals(LinkHealth.ONLINE, linkHealth(true, true, 2))
    }

    @Test fun endpointNeverDisplaysSecretsOrPaths() {
        assertEquals("node.invalid:8080", endpointLabel("https://a:b@node.invalid:8080/route?k=ignored#frag"))
        assertNull(endpointLabel("file:///private"))
        assertNull(endpointLabel("not a url"))
    }

    @Test fun consentAndTransportCannotBeMistakenForProtection() {
        assertEquals(TunnelHealth.UNCONFIRMED, tunnelHealth(null, null, null, now, retainedState = true))
        assertEquals(TunnelHealth.UNKNOWN, tunnelHealth(null, null, null, now))
        assertEquals(TunnelHealth.DISCONNECTED, tunnelHealth("IDLE", null, null, now, retainedState = true))
        assertEquals(TunnelHealth.NO_CONSENT, tunnelHealth("CONSENT_REQUIRED", null, null, now))
        assertEquals(TunnelHealth.PENDING, tunnelHealth("TRANSPORT_READY", null, now, now))
        assertEquals(TunnelHealth.UNCONFIRMED, tunnelHealth("RECONCILIATION_REQUIRED", now/1000, now, now))
        assertEquals(TunnelHealth.UNCONFIRMED, tunnelHealth("GUARD_UNCONFIRMED", null, now, now))
        assertEquals(TunnelHealth.DISCONNECTED, tunnelHealth("DISCONNECTED_CONFIRMED", null, now, now))
    }

    private val now = 1_790_000_000_000L

    @Test fun staleFutureAndMissingHandshakesNeverTurnTheIndicatorGreen() {
        fun state(handshake: Long?, sample: Long?) = tunnelHealth("HANDSHAKE_CONFIRMED", handshake, sample, now)
        val sec = now / 1000
        assertEquals(TunnelHealth.PROTECTED, state(sec - 180, now - 15_000))
        assertEquals(TunnelHealth.UNKNOWN, state(sec - 181, now))
        assertEquals(TunnelHealth.UNKNOWN, state(sec, now - 15_001))
        assertEquals(TunnelHealth.UNKNOWN, state(sec + 1, now))
        assertEquals(TunnelHealth.UNKNOWN, state(sec, now + 1))
        assertEquals(TunnelHealth.UNKNOWN, state(null, now))
        assertEquals(TunnelHealth.UNKNOWN, state(sec, null))
    }
}
