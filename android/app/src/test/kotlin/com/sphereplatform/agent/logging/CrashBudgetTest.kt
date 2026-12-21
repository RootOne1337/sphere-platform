package com.sphereplatform.agent.logging

import org.junit.Assert.*
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder

class CrashBudgetTest {
    @get:Rule val folder = TemporaryFolder()

    @Test fun boundsEveryAppendAndPreservesTheNewestUtf8Evidence() {
        val file = folder.newFile()
        repeat(12) {
            CrashHandler.appendCrash(file, ("Сбой 🌐 $it\n".repeat(6_000) + "marker-$it\n").toByteArray())
            assertTrue(file.length() <= 256 * 1024L)
        }
        val text = file.readText()
        assertTrue(text.endsWith("marker-11\n"))
        assertTrue(text.contains("marker-10\n"))
        assertFalse(text.contains('\uFFFD'))
    }
}
