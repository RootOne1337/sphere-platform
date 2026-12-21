package com.sphereplatform.agent.compat

import android.os.Build
import androidx.annotation.ChecksSdkIntAtLeast
import java.util.concurrent.TimeUnit

/** Android added Process.isAlive, waitFor(timeout) and destroyForcibly in API 26. */
@ChecksSdkIntAtLeast(api = 26)
private fun supportsProcessApi(): Boolean =
    Build.VERSION.SDK_INT >= 26 || Build.VERSION.SDK_INT == 0 // Android stub on the Java 17 host.

internal fun Process.running(): Boolean = if (supportsProcessApi()) isAlive else legacyRunning()

internal fun Process.legacyRunning(): Boolean = try {
    exitValue()
    false
} catch (_: IllegalThreadStateException) {
    true
}

internal fun Process.terminate() {
    if (supportsProcessApi()) destroyForcibly() else destroy()
}

/** Poll without spawning a waiter per command, even when the child stops responding. */
@Throws(InterruptedException::class)
internal fun Process.awaitExit(timeout: Long, unit: TimeUnit): Boolean {
    if (supportsProcessApi()) return waitFor(timeout, unit)
    return awaitLegacyExit(timeout, unit) { running() }
}

internal fun awaitLegacyExit(timeout: Long, unit: TimeUnit, alive: () -> Boolean): Boolean {
    val budget = unit.toNanos(timeout.coerceAtLeast(0))
    val start = System.nanoTime()
    while (alive()) {
        val remaining = budget - (System.nanoTime() - start)
        if (remaining <= 0) return false
        TimeUnit.NANOSECONDS.sleep(minOf(remaining, 10_000_000L))
    }
    return true
}
