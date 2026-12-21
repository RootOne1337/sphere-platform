package com.sphereplatform.agent.root

import com.sphereplatform.agent.compat.awaitExit
import com.sphereplatform.agent.compat.terminate
import java.util.concurrent.TimeUnit

/** User-initiated read-only check. Never set permissions, policies or boot state. */
internal object RootCheck {
    fun check(): Boolean {
        return try {
            val process = Runtime.getRuntime().exec(arrayOf("su", "-c", "id"))
            val completed = process.awaitExit(12, TimeUnit.SECONDS)
            if (!completed) {
                process.terminate()
                false
            } else if (process.exitValue() == 0) {
                process.inputStream.bufferedReader().use { it.readText() }.contains("uid=0")
            } else {
                false
            }
        } catch (_: Exception) {
            false
        }
    }
}
