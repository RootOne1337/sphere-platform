package com.sphereplatform.agent.logging

import android.util.Log
import timber.log.Timber
import java.util.regex.Pattern

/**
 * Defense in depth for bounded diagnostics. Never pass raw credentials, request
 * bodies or profiles to a logger. A tail can start mid-value and secrets without
 * recognizable field names cannot be identified reliably.
 */
internal object DiagnosticFilter {
    // Drop the rest of the affected line, including quoted values containing
    // whitespace, embedded separators and multiple credentials in one URL.
    private val secret = Pattern.compile(
        """(?i)(?:\bBearer[ \t]+|[?&]key=|(?:https?|wss?)://[^\s/@]+@|""" +
            """(?<![a-z0-9])(?:authorization|cookie|api[-_]?key|(?:access|refresh|id)?[-_]?token|""" +
            """(?:enrollment|enroll|private|preshared)[-_]?key|password|passphrase|client[-_]?secret)""" +
            """["']?[ \t]*[:=])[^\r\n]*""",
    )

    fun clean(message: String): String {
        if (message.isEmpty()) return message
        val matcher = secret.matcher(message)
        if (!matcher.find()) return message
        // Every match is longer than the mask. Preserve bounded byte budgets.
        return matcher.replaceAll("**")
    }
}

/** Avoid mirroring high-rate debug messages to Logcat on every emulator. */
internal class DiagnosticDebugTree : Timber.DebugTree() {
    override fun isLoggable(tag: String?, priority: Int): Boolean = priority >= Log.INFO

    override fun log(priority: Int, tag: String?, message: String, t: Throwable?) {
        // Timber has already incorporated the stack trace into the message.
        super.log(priority, tag?.let(DiagnosticFilter::clean), DiagnosticFilter.clean(message), null)
    }
}
