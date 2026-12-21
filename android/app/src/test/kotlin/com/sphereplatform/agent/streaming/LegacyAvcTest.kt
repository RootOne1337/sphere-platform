package com.sphereplatform.agent.streaming

import org.junit.Assert.*
import org.junit.Test

class LegacyAvcTest {
    @Test fun onlyOriginalSoftwareCodecOnLollipop() {
        val software = listOf(LegacyAvc.CODEC)
        assertTrue(LegacyAvc.applies(21, software))
        assertTrue(LegacyAvc.applies(22, software))
        assertFalse(LegacyAvc.applies(23, software))
        assertFalse(LegacyAvc.applies(21, emptyList()))
        assertFalse(LegacyAvc.applies(21, software + "vendor.avc"))
        assertFalse(LegacyAvc.applies(21, listOf("vendor.avc")))
    }

    @Test fun fallbackKeepsInputAndDisplayGeometryAlignedInBothOrientations() {
        for ((w, h) in listOf(720 to 1280, 1920 to 1080)) {
            val result = LegacyAvc.fit(VirtualDisplayManager.DisplayConfig(w, h, 320))
            assertEquals(320, result.dpi)
            assertEquals(w > h, result.width > result.height)
            assertEquals(0, result.width % 16)
            assertEquals(0, result.height % 16)
            assertEquals(350, result.width * result.height / 256)
            assertEquals(24, LegacyAvc.FPS)
            assertTrue(LegacyAvc.INITIAL in LegacyAvc.MIN..LegacyAvc.MAX)
        }
    }
}
