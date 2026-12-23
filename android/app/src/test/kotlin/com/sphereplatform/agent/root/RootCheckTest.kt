package com.sphereplatform.agent.root

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class RootCheckTest {
    @Test fun matchesTheRealUidOfIdOutputOnly() {
        for (id in listOf("uid=0(root) gid=0(root)", "uid=0 gid=0", "uid=0")) {
            assertTrue(id, RootCheck.isRootIdentity(id))
        }
        for (text in listOf("uid=10061(u0_a61) euid=0(root)", "euid=0", "uid=01", "uid=0fake",
            "denied uid=0", "su: permission denied", "")) {
            assertFalse(text, RootCheck.isRootIdentity(text))
        }
    }

    @Test fun includesTheWholeUserDecisionWindow() {
        assertTrue(RootCheck.DECISION_SECONDS in 31L..45L)
    }
}
