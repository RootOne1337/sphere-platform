package com.sphereplatform.agent.root

import com.sphereplatform.agent.compat.awaitExit
import com.sphereplatform.agent.compat.terminate
import java.util.concurrent.TimeUnit

/** User-initiated read-only check. Never set permissions, policies or boot state. */
internal object RootCheck {
    // A user may legitimately take the entire 30 s LDPlayer decision window.
    // Wait only on the explicit UI check, never on a background VPN request.
    internal const val DECISION_SECONDS = 40L

    internal fun isRootIdentity(line: String): Boolean =
        Regex("""^uid=0(?:\([^\r\n)]*\))?(?:\s|$)""").containsMatchIn(line.trimStart())

    fun check(): Boolean {
        return try {
            val process = Runtime.getRuntime().exec(arrayOf("su", "-c", "id"))
            val completed = process.awaitExit(DECISION_SECONDS, TimeUnit.SECONDS)
            if (!completed) {
                process.terminate()
                false
            } else if (process.exitValue() == 0) {
                process.inputStream.bufferedReader().use { isRootIdentity(it.readLine().orEmpty()) }
            } else {
                false
            }
        } catch (_: Exception) {
            false
        }
    }
}
