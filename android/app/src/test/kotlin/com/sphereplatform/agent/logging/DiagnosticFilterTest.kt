package com.sphereplatform.agent.logging

import org.junit.Assert.*
import org.junit.Test

class DiagnosticFilterTest {
    @Test fun removesHeaderQueryCredentialsAndProfilesButPreservesTheFollowingRecord() {
        for (line in listOf(
            "Authorization: Bearer example-secret",
            "auth failed Bearer example-secret",
            "wss://user:example-secret@unit.invalid/stream",
            "https://unit.invalid/?api_key=example-secret",
            "sphere://enroll?server=unit.invalid&key=example-secret",
            "X-Api-Key: example-secret",
            "privateKey = example-secret",
            "PresharedKey=example-secret",
            """{"refresh_token": "example-secret with spaces"}""",
            "COOKIE: id=example-secret",
            "client-secret : example-secret",
        )) {
            val text = "opening\n$line\r\nconnection closed"
            val safe = DiagnosticFilter.clean(text)
            assertFalse(safe.contains("example-secret"))
            assertTrue(safe.endsWith("\r\nconnection closed"))
            assertTrue(safe.toByteArray().size <= text.toByteArray().size)
            assertEquals(safe, DiagnosticFilter.clean(safe))
        }
    }

    @Test fun ordinaryLifecycleEventsDoNotAllocateAnotherStringOrLoseMetrics() {
        val message = "ws_lifecycle socket_closed code=1001 token_refreshes=2 pss_kib=40163"
        assertSame(message, DiagnosticFilter.clean(message))
        assertEquals("", DiagnosticFilter.clean(""))
    }

    @Test fun redactsLongSingleLineAndRepeatedMarkersWithinTheLogBudget() {
        val many = "password=one ".repeat(20_000)
        assertEquals("**", DiagnosticFilter.clean(many))
        assertEquals("**\n**", DiagnosticFilter.clean("apiKey=x\ntoken=y"))
    }
}
