package com.sphereplatform.agent.streaming

import android.hardware.display.DisplayManager
import android.os.Handler
import android.view.Display

/**
 * Android may deliver DISPLAY_CHANGED before the application receives the new
 * display metrics. Reading them inside the callback can lag by one rotation.
 * Batch bursts and check once more after the configuration has settled.
 * No repeating timer is active during normal viewing or standby.
 */
internal class DisplayGeometryWatcher(
    private val handler: Handler,
    private val checkGeometry: () -> Unit,
) : DisplayManager.DisplayListener, Runnable {
    private var closed = false
    private var pending = false

    override fun onDisplayAdded(id: Int) = Unit
    override fun onDisplayRemoved(id: Int) = Unit

    @Synchronized
    override fun onDisplayChanged(id: Int) {
        if (closed || id != Display.DEFAULT_DISPLAY) return
        if (!pending) {
            pending = handler.postDelayed(this, 80L)
        }
        handler.removeCallbacks(trailing)
        handler.postDelayed(trailing, 480L)
    }

    private val trailing = Runnable {
        if (synchronized(this) { !closed }) checkGeometry()
    }

    override fun run() {
        synchronized(this) {
            pending = false
            if (closed) return
        }
        // A rebind may close this watcher. Never call into capture under its lock.
        checkGeometry()
    }

    @Synchronized
    fun close() {
        closed = true
        handler.removeCallbacks(this)
        handler.removeCallbacks(trailing)
    }
}
