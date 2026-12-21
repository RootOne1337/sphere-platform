package com.sphereplatform.agent.streaming

import android.app.Application
import android.os.Handler
import android.os.Looper
import android.view.Display
import java.util.concurrent.TimeUnit
import org.junit.Assert.assertEquals
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import org.robolectric.annotation.LooperMode

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [28], manifest = Config.NONE, application = Application::class)
@LooperMode(LooperMode.Mode.PAUSED)
class DisplayGeometryWatcherTest {
    private val looper get() = Looper.getMainLooper()
    private fun advance(ms: Long) = shadowOf(looper).idleFor(ms, TimeUnit.MILLISECONDS)

    @Test fun delayedConfigurationIsObservedWithoutWaitingForAnotherRotation() {
        var source = CaptureDisplayGeometry(720, 1280, 0, 320)
        val samples = mutableListOf<VirtualDisplayManager.DisplayConfig>()
        val watcher = DisplayGeometryWatcher(Handler(looper)) {
            samples.add(VirtualDisplayManager.configForDisplay(source, false))
        }
        repeat(30) { watcher.onDisplayChanged(Display.DEFAULT_DISPLAY) }
        assertEquals(0, samples.size)
        advance(120)
        assertEquals(listOf(VirtualDisplayManager.DisplayConfig(720, 1280)), samples)
        source = source.copy(width = 1280, height = 720, rotation = 1)
        advance(500)
        assertEquals(VirtualDisplayManager.DisplayConfig(1280, 720), samples.last())
        advance(5_000)
        assertEquals(2, samples.size)
        watcher.close()
    }

    @Test fun ignoredDisplaysAndRetiredCaptureNeverScheduleNewChecks() {
        var checks = 0
        val watcher = DisplayGeometryWatcher(Handler(looper)) { checks++ }
        watcher.onDisplayChanged(2)
        watcher.onDisplayAdded(4)
        watcher.onDisplayRemoved(2)
        advance(750)
        assertEquals(0, checks)
        watcher.onDisplayChanged(Display.DEFAULT_DISPLAY)
        watcher.close()
        watcher.onDisplayChanged(Display.DEFAULT_DISPLAY)
        advance(750)
        assertEquals(0, checks)
    }

    @Test fun rebindCancelsTheTrailingReadOwnedByTheOldSession() {
        var checks = 0
        lateinit var watcher: DisplayGeometryWatcher
        watcher = DisplayGeometryWatcher(Handler(looper)) { checks++; watcher.close() }
        watcher.onDisplayChanged(Display.DEFAULT_DISPLAY)
        advance(750)
        assertEquals(1, checks)
    }
}
