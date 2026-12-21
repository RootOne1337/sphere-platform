package com.sphereplatform.agent.streaming

import android.app.Application
import android.graphics.PixelFormat
import android.media.Image
import android.media.ImageReader
import android.view.Surface
import io.mockk.*
import org.junit.Assert.*
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [28], manifest = Config.NONE, application = Application::class)
class DetachedReaderSlotTest {
    private val display = mockk<VirtualDisplayManager>()
    private val slot = DetachedReaderSlot()

    private fun reader(): ImageReader = mockk<ImageReader>(relaxed = true).apply {
        every { width } returns 720
        every { height } returns 1280
        every { imageFormat } returns PixelFormat.RGBA_8888
        every { surface } returns mockk<Surface> { every { isValid } returns true }
        every { acquireLatestImage() } returns null
    }

    @Test fun onlyAndroidNineOnIntelUsesTheWorkaround() {
        for (api in 21..37) {
            assertEquals(api == 28, DetachedReaderSlot.supported(api, arrayOf("x86", "armeabi-v7a")))
            assertEquals(api == 28, DetachedReaderSlot.supported(api, arrayOf("x86_64")))
            assertFalse(DetachedReaderSlot.supported(api, arrayOf("arm64-v8a")))
            assertFalse(DetachedReaderSlot.supported(api, emptyArray()))
            assertFalse(DetachedReaderSlot.supported(api, null))
        }
    }

    @Test fun drainAtPauseAndAgainBeforeTakingTheQueueWithoutReadingOldPixels() {
        val old = mockk<Image>(relaxed = true)
        val late = mockk<Image>(relaxed = true)
        val reader = reader()
        every { reader.acquireLatestImage() } returnsMany listOf(old, late)
        slot.retire(reader, display)
        assertSame(reader, slot.take(display, 720, 1280))
        assertNull(slot.take(display, 720, 1280))
        verifyOrder {
            old.close()
            reader.discardFreeBuffers()
            late.close()
            reader.discardFreeBuffers()
        }
        verify(exactly = 0) { old.planes }
        verify(exactly = 0) { late.planes }
        verify(exactly = 0) { reader.close() }
    }

    @Test fun neverTransferAQueueToAnotherDisplayOrAcrossSizeChanges() {
        val old = reader()
        val rotated = reader()
        slot.retire(old, display)
        assertNull(slot.take(mockk<VirtualDisplayManager>(), 720, 1280))
        slot.retire(rotated, display)
        assertNull(slot.take(display, 1280, 720))
        slot.clear()
        verify(exactly = 1) { old.close() }
        verify(exactly = 1) { rotated.close() }
    }

    @Test fun aBrokenQueueIsRetiredAtEitherDrainPoint() {
        val failed = reader()
        every { failed.discardFreeBuffers() } throws IllegalStateException()
        slot.retire(failed, display)
        assertNull(slot.take(display, 720, 1280))
        val stale = reader()
        slot.retire(stale, display)
        every { stale.acquireLatestImage() } throws IllegalStateException()
        assertNull(slot.take(display, 720, 1280))
        verify(exactly = 1) { failed.close() }
        verify(exactly = 1) { stale.close() }
    }

    @Test fun finalStopReleasesTheOnlySlotEvenIfNoOtherViewerArrives() {
        val a = reader()
        val b = reader()
        val active = reader()
        slot.retire(a, display)
        slot.retire(b, display)
        slot.retire(active, null)
        slot.clear()
        assertNull(slot.take(display, 720, 1280))
        for (r in listOf(a, b, active)) verify(exactly = 1) { r.close() }
    }
}
