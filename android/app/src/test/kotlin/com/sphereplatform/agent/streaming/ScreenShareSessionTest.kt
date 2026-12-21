package com.sphereplatform.agent.streaming

import com.sphereplatform.agent.streaming.ScreenShareSession.Mode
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
        assertNull(freshProcess.pendingRequest())
    }

    @Test fun explicitStandbyHandlesLateViewerReconnectAndIdempotentPackets() {
        assertTrue(session.attach(localService, Mode.UNTIL_STOPPED, null) { signals++ })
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

    @Test fun onceCannotFollowAnotherViewerOrAStalePermissionResult() {
        session.viewer(true)
        val stale = session.pendingRequest()
        session.viewer(false)
        assertFalse(session.attach(localService, Mode.ONCE, stale) {})
        session.viewer(true)
        assertFalse(session.attach(localService, Mode.ONCE, stale) {})
        assertTrue(session.attach(localService, Mode.ONCE, session.pendingRequest()) {})
        assertEquals(Next.SEND, session.next(localService, false))
        session.viewer(false)
        session.viewer(true)
        assertEquals(Next.END, session.next(localService, true))
    }

    @Test fun retiredOwnerCannotCloseANewSessionOrResumeItsFrames() {
        assertTrue(session.attach(localService, Mode.UNTIL_STOPPED, null) {})
        val replacement = Any()
        assertFalse(session.attach(replacement, Mode.UNTIL_STOPPED, null) {})
        session.detach(localService)
        session.viewer(true)
        assertTrue(session.attach(replacement, Mode.UNTIL_STOPPED, null) {})
        session.detach(localService)
        assertEquals(Next.END, session.next(localService, false))
        assertEquals(Next.SEND, session.next(replacement, false))
        session.detach(replacement)
        assertNull(session.pendingRequest())
    }
}
