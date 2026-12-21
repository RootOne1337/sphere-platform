package com.sphereplatform.agent.compat

import java.util.concurrent.TimeUnit
import org.junit.Assert.*
import org.junit.Test

class ProcessCompatTest {
    @Test fun legacyLivenessReadsTheJavaProcessExitContract() {
        val process = io.mockk.mockk<Process>()
        io.mockk.every { process.exitValue() } throws IllegalThreadStateException()
        assertTrue(process.legacyRunning())
        io.mockk.every { process.exitValue() } returns 1
        assertFalse(process.legacyRunning())
    }

    @Test fun expiredDeadlineNeverWaitsForALiveProcess() {
        assertFalse(awaitLegacyExit(0, TimeUnit.SECONDS) { true })
        assertTrue(awaitLegacyExit(0, TimeUnit.NANOSECONDS) { false })
        assertFalse(awaitLegacyExit(-9, TimeUnit.MINUTES) { true })
    }

    @Test fun waitsUntilAnExitIsObserved() {
        var calls = 0
        assertTrue(awaitLegacyExit(2, TimeUnit.SECONDS) { ++calls == 1 })
        assertEquals(2, calls)
    }

    @Test fun interruptIsObservable() {
        Thread.currentThread().interrupt()
        try {
            assertThrows(InterruptedException::class.java) {
                awaitLegacyExit(5, TimeUnit.SECONDS) { true }
            }
        } finally {
            Thread.interrupted()
        }
    }
}
