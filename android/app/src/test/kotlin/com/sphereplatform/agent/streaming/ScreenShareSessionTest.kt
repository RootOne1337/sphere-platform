package com.sphereplatform.agent.streaming

import com.sphereplatform.agent.streaming.ScreenShareSession.Next
import org.junit.Assert.*
import org.junit.Test

class ScreenShareSessionTest {
    private val session = ScreenShareSession()
    private val localService = Any()
    private var signals = 0

    @Test fun noServerPacketCanCreateOrRestoreAProjection() {
        assertFalse(session.viewer(true))
        assertFalse(session.isOpen())
        assertEquals(Next.END, session.next(localService, false))
        val freshProcess = ScreenShareSession()
        assertFalse(freshProcess.isOpen())
        assertFalse(freshProcess.viewerRequested())
    }

    @Test fun explicitStandbyHandlesLateViewerReconnectAndIdempotentPackets() {
        assertTrue(session.attach(localService) { signals++ })
        assertEquals(Next.KEEP, session.next(localService, false))
        repeat(500) {
            assertTrue(session.viewer(true))
            assertTrue(session.viewer(true))
            assertEquals(Next.SEND, session.next(localService, false))
            assertEquals(Next.KEEP, session.next(localService, true))
            assertTrue(session.viewer(false))
            assertTrue(session.viewer(false))
            assertEquals(Next.PAUSE, session.next(localService, true))
            assertEquals(Next.KEEP, session.next(localService, false))
        }
        assertEquals(1_000, signals)
        session.detach(localService)
        assertFalse(session.viewer(true))
        assertFalse(session.isOpen())
        assertEquals(1_000, signals)
    }

    @Test fun viewerLeavingDuringFirstApprovalCannotStartVideo() {
        session.viewer(true)
        session.viewer(false)
        assertTrue(session.attach(localService) { signals++ })
        assertEquals(Next.KEEP, session.next(localService, false))
        assertEquals(0, signals)
        session.viewer(true)
        assertEquals(Next.SEND, session.next(localService, false))
        session.viewer(false)
        assertEquals(Next.PAUSE, session.next(localService, true))
        assertTrue(session.isOpen())
    }

    @Test fun pendingViewerStartsOnFirstLocalApprovalWithoutAnotherServerPacket() {
        assertFalse(session.viewer(true))
        assertTrue(session.attach(localService) { signals++ })
        assertEquals(Next.SEND, session.next(localService, false))
        session.detach(localService)
        assertFalse(session.viewerRequested())
        assertFalse(session.isOpen())
        assertEquals(Next.END, session.next(localService, true))
    }

    @Test fun retiredOwnerCannotCloseANewSessionOrResumeItsFrames() {
        assertTrue(session.attach(localService) {})
        val replacement = Any()
        assertFalse(session.attach(replacement) {})
        session.detach(localService)
        session.viewer(true)
        assertTrue(session.attach(replacement) {})
        session.detach(localService)
        assertEquals(Next.END, session.next(localService, false))
        assertEquals(Next.SEND, session.next(replacement, false))
        session.detach(replacement)
        assertFalse(session.viewerRequested())
    }
}
