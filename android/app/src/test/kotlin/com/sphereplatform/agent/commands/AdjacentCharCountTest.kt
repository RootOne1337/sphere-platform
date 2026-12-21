package com.sphereplatform.agent.commands

import org.junit.Assert.assertEquals
import org.junit.Test

class AdjacentCharCountTest {
    @Test fun handlesCodePointsInEitherDirection() {
        for (backward in listOf(false, true)) {
            assertEquals(0, adjacentCharCount("", backward))
            assertEquals(1, adjacentCharCount("Я", backward))
            assertEquals(2, adjacentCharCount("🚲", backward))
            assertEquals(0, adjacentCharCount("\uD83D", backward))
            assertEquals(0, adjacentCharCount("\uDEB2", backward))
        }
        assertEquals(1, adjacentCharCount("🚲x", true))
        assertEquals(2, adjacentCharCount("🚲x", false))
    }
}
