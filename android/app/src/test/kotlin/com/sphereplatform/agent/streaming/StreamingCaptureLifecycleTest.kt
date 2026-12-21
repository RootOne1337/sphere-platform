package com.sphereplatform.agent.streaming

import android.app.Application
import android.graphics.Bitmap
import android.graphics.Canvas
import android.media.Image
import android.media.ImageReader
import android.media.projection.MediaProjection
import android.os.Handler
import android.view.Surface
import com.sphereplatform.agent.BuildConfig
import com.sphereplatform.agent.ws.SphereWebSocketClientContract
import io.mockk.*
import org.junit.After
import org.junit.Assert.*
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.annotation.Config
import java.nio.ByteBuffer
import java.util.concurrent.CountDownLatch
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [28], manifest = Config.NONE, application = Application::class)
class StreamingCaptureLifecycleTest {
    private lateinit var manager: StreamingManagerImpl
    private val wsClient = mockk<SphereWebSocketClientContract>(relaxed = true)
    private val qualityMonitor = StreamQualityMonitor()
    private val frameThrottle = mockk<FrameThrottle>(relaxed = true)
    private val reader = mockk<ImageReader>(relaxed = true)
    private val bitmap = mockk<Bitmap>(relaxed = true)
    private val image = mockk<Image>(relaxed = true)
    private val encoderSurface = mockk<Surface>(relaxed = true)
    private val canvas = mockk<Canvas>(relaxed = true)
    private val listeners = mutableListOf<ImageReader.OnImageAvailableListener>()
    private val projection = mockk<MediaProjection>(relaxed = true)

    @Before fun setup() {
        mockkStatic(ImageReader::class)
        mockkStatic(Bitmap::class)
        mockkConstructor(H264Encoder::class)
        mockkConstructor(VirtualDisplayManager::class)
        every { anyConstructed<H264Encoder>().start() } returns encoderSurface
        every { anyConstructed<H264Encoder>().stop() } just Runs
        every { anyConstructed<H264Encoder>().requestKeyFrame() } returns true
        every { anyConstructed<VirtualDisplayManager>().createDisplay(any(), any()) } returns mockk(relaxed = true)
        every { anyConstructed<VirtualDisplayManager>().release() } just Runs
        every { ImageReader.newInstance(any(), any(), any(), any()) } returns reader
        every { reader.setOnImageAvailableListener(any(), any()) } answers {
            firstArg<ImageReader.OnImageAvailableListener?>()?.let { listeners.add(it) }
        }
        val plane = mockk<Image.Plane>()
        every { image.planes } returns arrayOf(plane)
        every { image.width } returns 4
        every { image.height } returns 4
        every { plane.rowStride } returns 16
        every { plane.pixelStride } returns 4
        every { plane.buffer } returns ByteBuffer.allocateDirect(64)
        every { reader.acquireLatestImage() } returns image
        every { encoderSurface.lockCanvas(null) } returns canvas
        every { Bitmap.createBitmap(any<Int>(), any<Int>(), Bitmap.Config.ARGB_8888) } returns bitmap
        every { bitmap.isRecycled } returns false
        every { frameThrottle.shouldRenderFrame(any()) } returns true
        manager = StreamingManagerImpl(RuntimeEnvironment.getApplication(), wsClient,
            frameThrottle, qualityMonitor)
        manager.gpuBridgeEnabled = false // CPU fixture is independent of canary build flags.
        manager.gpuPlanarInputEnabled = false
        manager.planarInputEnabled = false
        manager.qualityProfilesEnabled = false
        manager.reusePieReader = false
        every { anyConstructed<H264Encoder>().adjustFrameRate(any()) } just Runs
        every { anyConstructed<H264Encoder>().frameIntervalMs } returns 34L
        every { anyConstructed<H264Encoder>().frameIntervalNs } returns 33_333_334L
    }

    @After fun cleanup() {
        manager.stop()
        unmockkAll()
    }

    @Test fun oneApprovedDisplaySurvivesThreeViewerCyclesWithoutIdleEncoding() {
        every { anyConstructed<VirtualDisplayManager>().createDisplay(any(), null) } returns mockk(relaxed = true)
        every { anyConstructed<VirtualDisplayManager>().detachSurface() } just Runs
        every { anyConstructed<VirtualDisplayManager>().reconfigureDisplay(any(), any()) } returns mockk(relaxed = true)
        manager.displayGeometry = { CaptureDisplayGeometry(960, 540, 0, 240) }
        manager.prepareStandby(projection)
        assertFalse(manager.isActive())
        verify(exactly = 0) { anyConstructed<H264Encoder>().start() }
        val sessions = mutableSetOf<String>()
        repeat(3) {
            manager.resumeDelivery()
            manager.resumeDelivery()
            assertTrue(manager.isActive())
            val capture = checkNotNull(manager.getInputSession())
            assertTrue(sessions.add(capture.epoch))
            val owner = Any()
            assertNotNull(manager.attachEncodedViewer(owner) {})
            manager.pauseDelivery()
            manager.pauseDelivery()
            assertFalse(manager.isActive())
            assertNull(manager.getInputSession())
            assertFalse(manager.isEncodedViewerCurrent(owner, capture))
        }
        verify(exactly = 1) { anyConstructed<VirtualDisplayManager>().createDisplay(any(), null) }
        verify(exactly = 3) { anyConstructed<VirtualDisplayManager>().reconfigureDisplay(any(), any()) }
        verify(exactly = 3) { anyConstructed<VirtualDisplayManager>().detachSurface() }
        verify(exactly = 3) { anyConstructed<H264Encoder>().stop() }
        verify(exactly = 3) { reader.close() }
        verify(exactly = 0) { anyConstructed<VirtualDisplayManager>().release() }
        manager.stop()
        manager.stop()
        verify(exactly = 1) { anyConstructed<VirtualDisplayManager>().release() }
        assertThrows(IllegalStateException::class.java) { manager.resumeDelivery() }
    }

    @Test fun pieReusesOnlyTheEmptyReaderAndReleasesItOnFinalStop() {
        manager.reusePieReader = true
        every { anyConstructed<VirtualDisplayManager>().detachSurface() } just Runs
        every { anyConstructed<VirtualDisplayManager>().reconfigureDisplay(any(), any()) } returns mockk(relaxed = true)
        manager.displayGeometry = { CaptureDisplayGeometry(960, 540, 0, 240) }
        every { reader.width } returns 1280
        every { reader.height } returns 720
        every { reader.imageFormat } returns android.graphics.PixelFormat.RGBA_8888
        every { reader.surface } returns mockk<Surface> { every { isValid } returns true }
        manager.prepareStandby(projection)
        repeat(3) {
            manager.resumeDelivery()
            assertNotNull(manager.getInputSession())
            manager.pauseDelivery()
            assertNull(manager.getInputSession())
            assertFalse(manager.isActive())
        }
        assertEquals(3, listeners.size)
        verify(exactly = 1) { ImageReader.newInstance(any(), any(), any(), any()) }
        verify(exactly = 3) { anyConstructed<H264Encoder>().stop() }
        verify(exactly = 3) { anyConstructed<VirtualDisplayManager>().detachSurface() }
        verify(exactly = 7) { image.close() }
        verify(exactly = 5) { reader.discardFreeBuffers() }
        verify(exactly = 0) { reader.close() }
        listeners.forEach { it.onImageAvailable(reader) }
        verify(exactly = 7) { reader.acquireLatestImage() }
        verify(exactly = 0) { encoderSurface.lockCanvas(null) }
        manager.stop()
        manager.stop()
        verify(exactly = 1) { reader.close() }
        verify(exactly = 1) { anyConstructed<VirtualDisplayManager>().release() }
    }

    @Test fun revokedDisplayEndsStandbyInsteadOfCreatingAnotherProjection() {
        every { anyConstructed<VirtualDisplayManager>().createDisplay(any(), null) } returns mockk(relaxed = true)
        every { anyConstructed<VirtualDisplayManager>().reconfigureDisplay(any(), any()) } throws SecurityException()
        manager.prepareStandby(projection)
        assertThrows(SecurityException::class.java) { manager.resumeDelivery() }
        assertFalse(manager.isActive())
        assertNull(manager.getInputSession())
        assertThrows(IllegalStateException::class.java) { manager.resumeDelivery() }
        verify(exactly = 1) { anyConstructed<VirtualDisplayManager>().release() }
        verify(exactly = 1) { anyConstructed<H264Encoder>().stop() }
    }

    @Test fun `GPU planar retirement fences source and defers codec stop until GL owner releases`() {
        manager.gpuPlanarInputEnabled = true; manager.planarInputEnabled = true
        every { anyConstructed<H264Encoder>().startPlanar() } just Runs
        lateinit var request: PlanarGpuRequest
        var release: (() -> Unit)? = null
        manager.planarGpuFactory = {
            request = it
            object : PlanarGpuSource {
                override fun start() = encoderSurface
                override fun close(afterRelease: () -> Unit) { release = afterRelease }
            }
        }
        manager.start(projection)
        assertTrue(request.valid())
        verify(exactly=0) { ImageReader.newInstance(any(),any(),any(),any()) }
        manager.stop()
        assertFalse(request.valid())
        val planes = I420Planes(2,2,ByteBuffer.allocate(4),2,ByteBuffer.allocate(1),1,ByteBuffer.allocate(1),1)
        assertFalse(request.submit(planes,1L))
        verify(exactly=0) { anyConstructed<H264Encoder>().stop() }
        checkNotNull(release).invoke()
        verify(exactly=1) { anyConstructed<H264Encoder>().stop() }
    }

    @Test fun `GPU planar init refusal falls back before a display token is consumed`() {
        manager.gpuPlanarInputEnabled = true; manager.planarInputEnabled = true
        every { anyConstructed<H264Encoder>().startPlanar() } just Runs
        var closed = 0
        manager.planarGpuFactory = {
            object : PlanarGpuSource {
                override fun start(): Surface = throw PlanarGpuSource.InitializationFailed(IllegalStateException("fixture"))
                override fun close(afterRelease: () -> Unit) { closed++; afterRelease() }
            }
        }
        manager.start(projection)
        assertTrue(manager.isActive()); assertEquals(1,closed)
        verify(exactly=1) { ImageReader.newInstance(any(),any(),any(),any()) }
        verify(exactly=1) { anyConstructed<VirtualDisplayManager>().createDisplay(any(),any()) }
        verify(exactly=0) { anyConstructed<H264Encoder>().stop() }
    }

    @Test fun `GPU planar display failure is terminal and never reuses projection for a fallback`() {
        manager.gpuPlanarInputEnabled = true; manager.planarInputEnabled = true
        every { anyConstructed<H264Encoder>().startPlanar() } just Runs
        every { anyConstructed<VirtualDisplayManager>().createDisplay(any(),any()) } throws IllegalStateException("fixture")
        var closed = 0
        manager.planarGpuFactory = {
            object : PlanarGpuSource {
                override fun start() = encoderSurface
                override fun close(afterRelease: () -> Unit) { closed++; afterRelease() }
            }
        }
        assertThrows(IllegalStateException::class.java) { manager.start(projection) }
        assertFalse(manager.isActive()); assertNull(manager.getInputSession()); assertEquals(1,closed)
        verify(exactly=1) { anyConstructed<VirtualDisplayManager>().createDisplay(any(),any()) }
        verify(exactly=0) { ImageReader.newInstance(any(),any(),any(),any()) }
    }

    @Test fun `quality change persists without replacing capture or retiring its direct subscriber`() {
        manager.qualityProfilesEnabled = true
        manager.codecSource = { w, h, _, _ -> StreamQualityPolicy.Source(w, h, 60f) }
        var bitrate = 2_000_000
        every { anyConstructed<H264Encoder>().adjustBitrate(any()) } answers { bitrate = firstArg(); true }
        every { anyConstructed<H264Encoder>().targetBitrateBps } answers { bitrate }
        every { frameThrottle.targetFps } returns 60
        manager.start(projection)
        val token = captureToken()
        val owner = Any(); val capture = checkNotNull(manager.attachEncodedViewer(owner) {})
        val snapshot = manager.configureStreamQuality(StreamQualitySettings("detail", 60, 12_000_000))
        assertSame(token, captureToken()); assertTrue(manager.isEncodedViewerCurrent(owner, capture))
        assertEquals(12_000_000, snapshot.active!!.targetBitrateBps)
        verify(exactly = 1) { anyConstructed<VirtualDisplayManager>().createDisplay(any(), any()) }
        verify(exactly = 0) { anyConstructed<H264Encoder>().stop() }
        val recreated = StreamingManagerImpl(RuntimeEnvironment.getApplication(), wsClient, frameThrottle, qualityMonitor)
        assertEquals(snapshot.settings, recreated.getStreamQuality().settings)
        RuntimeEnvironment.getApplication().getSharedPreferences("sphere_stream_quality_v1", android.content.Context.MODE_PRIVATE).edit().clear().commit()
    }

    @Test fun `rotation changes capture identity once and reuses the projections existing display`() {
        var source = CaptureDisplayGeometry(960, 540, 0, 240)
        manager.displayGeometry = { source }
        every { anyConstructed<VirtualDisplayManager>().detachSurface() } just Runs
        every { anyConstructed<VirtualDisplayManager>().reconfigureDisplay(any(), any()) } returns mockk(relaxed = true)
        val invalidations = mockk<() -> Unit>(relaxed = true)
        manager.setInputInvalidationListener(invalidations)
        manager.start(projection)
        val owner = Any(); val before = checkNotNull(manager.attachEncodedViewer(owner) {})
        source = source.copy(width = 540, height = 960, rotation = 1)
        manager.reconfigureIfDisplayChanged()
        val after = checkNotNull(manager.getInputSession())
        assertNotEquals(before.epoch, after.epoch)
        assertEquals(540, after.physicalWidth); assertEquals(960, after.physicalHeight)
        assertEquals(1, after.rotation)
        assertFalse(manager.isEncodedViewerCurrent(owner, before))
        assertTrue(manager.isActive())
        verify(exactly = 1) { invalidations() }
        verify(exactly = 1) { anyConstructed<VirtualDisplayManager>().createDisplay(any(), any()) }
        verify(exactly = 1) { anyConstructed<VirtualDisplayManager>().reconfigureDisplay(any(), any()) }
        verify(exactly = 0) { anyConstructed<VirtualDisplayManager>().release() }
        manager.reconfigureIfDisplayChanged()
        assertEquals(after, manager.getInputSession())
        verify(exactly = 1) { anyConstructed<VirtualDisplayManager>().reconfigureDisplay(any(), any()) }
    }

    @Test fun `same size half turn changes input epoch and a failed rebind releases retained native resources`() {
        var source = CaptureDisplayGeometry(960, 540, 0, 240)
        manager.displayGeometry = { source }
        every { anyConstructed<VirtualDisplayManager>().detachSurface() } just Runs
        every { anyConstructed<VirtualDisplayManager>().reconfigureDisplay(any(), any()) } throws IllegalStateException("fixture")
        manager.start(projection)
        source = source.copy(rotation = 2)
        manager.reconfigureIfDisplayChanged()
        assertFalse(manager.isActive()); assertNull(manager.getInputSession())
        verify(exactly = 1) { anyConstructed<VirtualDisplayManager>().release() }
    }

    @Test fun `codec refusal leaves the prior device preference and capture current`() {
        manager.qualityProfilesEnabled = true
        manager.codecSource = { w, h, _, _ -> StreamQualityPolicy.Source(w, h, 60f) }
        manager.start(projection)
        val before = manager.getStreamQuality().settings
        val token = captureToken()
        every { anyConstructed<H264Encoder>().adjustBitrate(any()) } returns false
        assertThrows(IllegalStateException::class.java) { manager.configureStreamQuality(StreamQualitySettings("detail")) }
        assertEquals(before, manager.getStreamQuality().settings); assertSame(token, captureToken())
    }

    @Test fun `rate estimate from a detached peer cannot retune the new viewer source`() {
        manager.qualityProfilesEnabled = true
        manager.codecSource = { w, h, _, _ -> StreamQualityPolicy.Source(w, h, 60f) }
        manager.start(projection)
        val old = Any(); val oldCapture = checkNotNull(manager.attachEncodedViewer(old) {})
        manager.detachEncodedViewer(old)
        val current = Any(); val capture = checkNotNull(manager.attachEncodedViewer(current) {})
        manager.onDirectRateEstimate(old, oldCapture, 100_000, 1)
        org.robolectric.Shadows.shadowOf(android.os.Looper.getMainLooper()).idle()
        verify(exactly = 0) { anyConstructed<H264Encoder>().adjustBitrate(any()) }
        assertTrue(manager.isEncodedViewerCurrent(current, capture))
    }

    @Test fun `idle surface refresh submits owned pixels without counting a new capture and stops with its session`() {
        // Retain the actual scheduled callback so late execution after stop/restart
        // can be checked without trying to idle a Looper that quitSafely retired.
        mockkConstructor(Handler::class)
        val scheduled = mutableListOf<Runnable>()
        every { anyConstructed<Handler>().postDelayed(capture(scheduled), 34L) } returns true
        every { anyConstructed<Handler>().removeCallbacksAndMessages(null) } just Runs
        var now = 1_000_000L
        manager.monotonicNs = { now }
        manager.start(projection)
        val retiredRefresh = scheduled.single()
        retiredRefresh.run()
        verify(exactly=0) { canvas.drawBitmap(any<Bitmap>(),any<android.graphics.Rect>(),any<android.graphics.Rect>(),any()) }
        listeners.last().onImageAvailable(reader)
        now += 1_000_000_000L
        retiredRefresh.run()
        verify(exactly=2) { canvas.drawBitmap(any<Bitmap>(),any<android.graphics.Rect>(),any<android.graphics.Rect>(),any()) }
        assertEquals(1L,manager.getQualityStats().captureFramesTotal)
        assertEquals(1L,manager.getQualityStats().renderedFramesTotal)
        assertEquals(1L,manager.getQualityStats().idleRefreshFramesTotal)
        val postsBeforeStop = scheduled.size
        manager.stop()
        now += 3_000_000_000L
        retiredRefresh.run()
        assertEquals("A retired callback must not schedule more work", postsBeforeStop, scheduled.size)
        verify(exactly = 1) { anyConstructed<Handler>().removeCallbacksAndMessages(null) }
        verify(exactly=2) { canvas.drawBitmap(any<Bitmap>(),any<android.graphics.Rect>(),any<android.graphics.Rect>(),any()) }

        manager.start(projection)
        val freshRefresh = scheduled.last()
        val postsAfterRestart = scheduled.size
        retiredRefresh.run()
        assertEquals("An obsolete callback must not reschedule in the new session", postsAfterRestart, scheduled.size)
        verify(exactly=2) { canvas.drawBitmap(any<Bitmap>(),any<android.graphics.Rect>(),any<android.graphics.Rect>(),any()) }
        listeners.last().onImageAvailable(reader)
        now += 1_000_000_000L
        freshRefresh.run()
        verify(exactly=4) { canvas.drawBitmap(any<Bitmap>(),any<android.graphics.Rect>(),any<android.graphics.Rect>(),any()) }
        assertEquals(1L, manager.getQualityStats().idleRefreshFramesTotal)
    }

    @Test fun `stop cannot close reader or recycle bitmap during native copy`() {
        val entered = CountDownLatch(1)
        val release = CountDownLatch(1)
        val readerClosed = CountDownLatch(1)
        val recycled = CountDownLatch(1)
        every { bitmap.copyPixelsFromBuffer(any()) } answers {
            entered.countDown()
            check(release.await(5, TimeUnit.SECONDS))
        }
        every { reader.close() } answers { readerClosed.countDown() }
        every { bitmap.recycle() } answers { recycled.countDown() }
        manager.start(projection)
        val executor = Executors.newFixedThreadPool(2)
        val frame = executor.submit { listeners.last().onImageAvailable(reader) }
        var stop: java.util.concurrent.Future<*>? = null
        try {
            assertTrue(entered.await(3, TimeUnit.SECONDS))
            val stopping = CountDownLatch(1)
            stop = executor.submit { stopping.countDown(); manager.stop() }
            assertTrue(stopping.await(3, TimeUnit.SECONDS))
            assertFalse("ImageReader native buffer freed while copy is active", readerClosed.await(200, TimeUnit.MILLISECONDS))
            assertEquals("Bitmap recycled while copy is active", 1L, recycled.count)
        } finally {
            release.countDown()
            frame.get(3, TimeUnit.SECONDS)
            stop?.get(3, TimeUnit.SECONDS)
            executor.shutdownNow()
        }
        assertTrue(readerClosed.await(1, TimeUnit.SECONDS))
        assertEquals(0L, recycled.count)
    }

    @Test fun `first ImageReader callback is active and rendered when virtual display starts`() {
        var streamingAtDisplayStart = false
        every { anyConstructed<VirtualDisplayManager>().createDisplay(any(), any()) } answers {
            streamingAtDisplayStart = manager.isActive()
            listeners.last().onImageAvailable(reader)
            mockk(relaxed = true)
        }

        manager.start(projection)

        assertTrue("capture must be active before VirtualDisplay emits its first frame", streamingAtDisplayStart)
        verify(exactly = 1) { reader.acquireLatestImage() }
        verify(exactly = 1) { bitmap.copyPixelsFromBuffer(any()) }
        verify(exactly = 1) { encoderSurface.lockCanvas(null) }
        verify(exactly = 1) { image.close() }
    }

    @Test fun `live mapping belongs to active capture and stop invalidates it`() {
        assertNull(manager.mapStreamPoints(listOf(StreamPoint(0, 0))))
        manager.start(projection)
        assertEquals(listOf(StreamPoint(0, 0)), manager.mapStreamPoints(listOf(StreamPoint(0, 0))))
        manager.stop()
        assertNull(manager.mapStreamPoints(listOf(StreamPoint(0, 0))))
    }

    @Test fun `virtual display startup failure rolls back the capture session`() {
        every { anyConstructed<VirtualDisplayManager>().createDisplay(any(), any()) } throws
            IllegalStateException("display unavailable")

        try {
            manager.start(projection)
            fail("start must propagate VirtualDisplay creation failure")
        } catch (expected: IllegalStateException) {
            assertEquals("display unavailable", expected.message)
        }

        assertFalse(manager.isActive())
        verify(exactly = 1) { reader.close() }
        verify(exactly = 1) { anyConstructed<H264Encoder>().stop() }
        verify(exactly = 1) { anyConstructed<VirtualDisplayManager>().release() }
    }

    @Test fun `queued image callback after stop cannot touch released reader`() {
        manager.start(projection)
        val callback = listeners.last()
        manager.stop()
        callback.onImageAvailable(reader)
        verify(exactly = 0) { reader.acquireLatestImage() }
        verify(exactly = 0) { bitmap.copyPixelsFromBuffer(any()) }
    }

    @Test fun `previous capture callback cannot render into a new session`() {
        manager.start(projection)
        val previous = listeners.last()
        manager.start(projection)
        previous.onImageAvailable(reader)
        verify(exactly = 0) { reader.acquireLatestImage() }
        listeners.last().onImageAvailable(reader)
        verify(exactly = 1) { bitmap.copyPixelsFromBuffer(any()) }
    }

    @Test fun `repeated stop releases each native resource once`() {
        manager.start(projection)
        listeners.last().onImageAvailable(reader)
        manager.stop()
        manager.stop()
        verify(exactly = 1) { reader.close() }
        verify(exactly = 1) { bitmap.recycle() }
        assertFalse(manager.isActive())
    }

    @Test fun `cached codec config resend is included in websocket queue telemetry`() {
        every { anyConstructed<H264Encoder>().cachedSps } returns byteArrayOf(0, 0, 0, 1, 0x67)
        every { anyConstructed<H264Encoder>().cachedPps } returns byteArrayOf(0, 0, 0, 1, 0x68)
        every { wsClient.sendBinary(any()) } returns false

        manager.start(projection)
        manager.onViewerConnected()

        val stats = manager.getQualityStats()
        assertEquals(2L, stats.webSocketQueueAttemptsTotal)
        assertEquals(0L, stats.webSocketQueueAcceptedTotal)
        assertEquals(2L, stats.webSocketQueueRejectedTotal)
        verify(exactly = 2) { wsClient.sendBinary(any()) }
    }

    @Test fun `viewer receives decoder config before an immediately produced sync picture`() {
        val packets = mutableListOf<ByteArray>()
        every { wsClient.sendBinary(capture(packets)) } returns true
        every { anyConstructed<H264Encoder>().cachedSps } returns byteArrayOf(0, 0, 0, 1, 0x67)
        every { anyConstructed<H264Encoder>().cachedPps } returns byteArrayOf(0, 0, 0, 1, 0x68)
        manager.start(projection)
        every { anyConstructed<H264Encoder>().requestKeyFrame() } answers {
            val idr = byteArrayOf(0, 0, 0, 1, 0x65)
            emitEncoded(idr, H264Encoder.FrameMetadata(true, 33_333L, idr.size))
            true
        }
        manager.onViewerConnected()
        val header = if (BuildConfig.CONTINUOUS_INPUT_CANARY) FramePackager.CAPTURE_HEADER_SIZE else FramePackager.HEADER_SIZE
        val version = if (BuildConfig.CONTINUOUS_INPUT_CANARY) FramePackager.CAPTURE_VERSION else FramePackager.VERSION
        packets.forEach { assertEquals(version, it[0]) }
        assertEquals(listOf(0x67, 0x68, 0x65), packets.map { it[header + 4].toInt() })
    }

    @Test fun `FPS budget cannot discard an already encoded reference picture`() {
        val packets = mutableListOf<ByteArray>()
        every { wsClient.sendBinary(capture(packets)) } returns true
        every { frameThrottle.shouldRenderFrame(any()) } returns false
        manager.start(projection)
        // SPS/PPS, IDR, then two reference slices arriving in a codec callback burst.
        // Their PTS are distinct even though callbacks need not arrive 33 ms apart.
        val units = listOf(0x67, 0x68, 0x65, 0x41, 0x41).mapIndexed { index, type ->
            byteArrayOf(0, 0, 0, 1, type.toByte(), index.toByte())
        }
        units.forEachIndexed { index, bytes ->
            emitEncoded(bytes, H264Encoder.FrameMetadata(
                isKeyFrame = index < 3, presentationTimeUs = index * 33_333L,
                sizeBytes = bytes.size, isCodecConfig = index < 2,
            ))
        }

        assertEquals("Every encoded NAL must reach the queue in original order", units.size, packets.size)
        val header = if (BuildConfig.CONTINUOUS_INPUT_CANARY) FramePackager.CAPTURE_HEADER_SIZE else FramePackager.HEADER_SIZE
        val version = if (BuildConfig.CONTINUOUS_INPUT_CANARY) FramePackager.CAPTURE_VERSION else FramePackager.VERSION
        units.zip(packets).forEach { (expected, packet) ->
            assertEquals(version, packet[0])
            assertArrayEquals(expected, packet.copyOfRange(header, packet.size))
        }
        assertEquals(3L, manager.getQualityStats().totalFrames)
        assertEquals(0L, manager.getQualityStats().frameThrottleDropsTotal)
        verify(exactly = 0) { frameThrottle.shouldRenderFrame(any()) }
    }

    @Test fun `raw capture over FPS budget closes images without copying or encoding them`() {
        every { frameThrottle.shouldRenderFrame(any()) } returns false
        manager.start(projection)
        repeat(2) { listeners.last().onImageAvailable(reader) }

        verify(exactly = 2) { image.close() }
        verify(exactly = 0) { bitmap.copyPixelsFromBuffer(any()) }
        verify(exactly = 0) { encoderSurface.lockCanvas(null) }
        assertEquals(2L, manager.getQualityStats().captureFramesTotal)
        assertEquals(0L, manager.getQualityStats().renderedFramesTotal)
        assertEquals(2L, manager.getQualityStats().captureThrottleDropsTotal)
        assertEquals(0L, manager.getQualityStats().frameThrottleDropsTotal)
    }

    @Test fun `stopped capture rejects late encoded output`() {
        manager.start(projection)
        val stoppedCapture = captureToken()
        manager.stop()
        val bytes = byteArrayOf(0, 0, 0, 1, 0x41)
        emitEncoded(bytes, H264Encoder.FrameMetadata(false, 33_333L, bytes.size), stoppedCapture)
        verify(exactly = 0) { wsClient.sendBinary(any()) }
    }

    @Test fun `direct delivery retains every coded picture while omitting duplicate WS packets and false drops`() {
        manager.start(projection)
        val owner = Any()
        val direct = mutableListOf<EncodedCaptureFrame>()
        val capture = checkNotNull(manager.attachEncodedViewer(owner, direct::add))
        var now = 100L
        manager.monotonicMs = { now }
        assertTrue(manager.renewLegacyVideoDelivery(owner, capture, false, 5000))
        val epoch = java.util.UUID.fromString(capture.epoch)
        for ((index, type) in listOf(0x65, 0x41, 0x41).withIndex()) {
            val nal = byteArrayOf(0, 0, 0, 1, type.toByte())
            emitEncoded(nal, H264Encoder.FrameMetadata(index == 0, (index + 1) * 33333L, nal.size), epoch=epoch)
            now++
        }
        manager.requestDirectKeyFrame()
        assertEquals(3, direct.size)
        assertEquals(listOf(1L, 2L, 3L), direct.map { it.sequence })
        verify(exactly=0) { wsClient.sendBinary(any()) }
        val stats = manager.getQualityStats()
        assertEquals(3L, stats.totalFrames)
        assertEquals(3L, stats.legacySuppressedPacketsTotal)
        assertEquals(15L, stats.legacySuppressedEncodedBytesTotal)
        assertEquals(0L, stats.webSocketQueueRejectedTotal)
        assertEquals(0L, stats.frameThrottleDropsTotal)
    }

    @Test fun `expired duplicate lease resumes at headers and IDR while RTP retains intervening references`() {
        // Construct the capture Handler under the mock. Installing it after
        // start() lets a real recovery callback race the test's packet list.
        mockkConstructor(Handler::class)
        val recoveries = mutableListOf<Runnable>()
        every { anyConstructed<Handler>().post(capture(recoveries)) } returns true
        manager.start(projection)
        val owner = Any()
        val direct = mutableListOf<EncodedCaptureFrame>()
        val capture = checkNotNull(manager.attachEncodedViewer(owner, direct::add))
        val epoch = java.util.UUID.fromString(capture.epoch)
        var now = 100L
        manager.monotonicMs = { now }
        val packets = mutableListOf<ByteArray>()
        every { wsClient.sendBinary(capture(packets)) } returns true
        every { anyConstructed<H264Encoder>().cachedSps } returns byteArrayOf(0,0,0,1,0x67)
        every { anyConstructed<H264Encoder>().cachedPps } returns byteArrayOf(0,0,0,1,0x68)
        // Keep the posted recovery on its owned handler rather than invoking a
        // lifecycle lock synchronously from the codec callback.
        assertTrue(manager.renewLegacyVideoDelivery(owner, capture, false, 1000))
        val delta = byteArrayOf(0,0,0,1,0x41)
        emitEncoded(delta, H264Encoder.FrameMetadata(false,33333,delta.size), epoch=epoch)
        now = 1100L
        emitEncoded(delta, H264Encoder.FrameMetadata(false,66666,delta.size), epoch=epoch)
        val idr = byteArrayOf(0,0,0,1,0x65)
        emitEncoded(idr, H264Encoder.FrameMetadata(true,99999,idr.size), epoch=epoch)
        assertEquals(3, direct.size)
        assertEquals(1, recoveries.size)
        assertEquals(listOf(0x67,0x68,0x65), packets.map {
            val header = if (it[0] == FramePackager.CAPTURE_VERSION) FramePackager.CAPTURE_HEADER_SIZE else FramePackager.HEADER_SIZE
            it[header+4].toInt()
        })
    }

    @Test fun `foreign or detached peer cannot suppress another current owner`() {
        manager.start(projection)
        val old = Any()
        val capture = checkNotNull(manager.attachEncodedViewer(old) {})
        assertFalse(manager.renewLegacyVideoDelivery(Any(),capture,false,5000))
        manager.detachEncodedViewer(old)
        val replacement = Any()
        val current = checkNotNull(manager.attachEncodedViewer(replacement) {})
        assertFalse(manager.renewLegacyVideoDelivery(old,capture,false,5000))
        manager.detachEncodedViewer(old)
        assertTrue(manager.isEncodedViewerCurrent(replacement,current))
        assertTrue(manager.renewLegacyVideoDelivery(replacement,current,false,5000))
        manager.stop()
        assertFalse(manager.renewLegacyVideoDelivery(replacement,current,false,5000))
    }

    @Test fun `GPU capture surface goes directly to VirtualDisplay without CPU images`() {
        mockkConstructor(SurfaceTextureEncoderBridge::class)
        val captureSurface = mockk<Surface>(relaxed = true)
        every { anyConstructed<SurfaceTextureEncoderBridge>().start() } returns captureSurface
        every { anyConstructed<SurfaceTextureEncoderBridge>().close(any()) } just Runs
        manager.gpuBridgeEnabled = true
        manager.start(projection)
        assertTrue(manager.isActive())
        verify(exactly = 1) { anyConstructed<VirtualDisplayManager>().createDisplay(any(), captureSurface) }
        verify(exactly = 0) { ImageReader.newInstance(any(), any(), any(), any()) }
        verify(exactly = 0) { encoderSurface.lockCanvas(any()) }
    }

    @Test fun `unavailable EGL falls back before creating the only VirtualDisplay`() {
        mockkConstructor(SurfaceTextureEncoderBridge::class)
        every { anyConstructed<SurfaceTextureEncoderBridge>().start() } throws
            SurfaceTextureEncoderBridge.InitializationFailed(IllegalStateException("no recordable EGL"))
        every { anyConstructed<SurfaceTextureEncoderBridge>().close(any()) } just Runs
        manager.gpuBridgeEnabled = true
        manager.start(projection)
        assertTrue(manager.isActive())
        verify(exactly = 1) { anyConstructed<VirtualDisplayManager>().createDisplay(any(), reader.surface) }
        verify(exactly = 1) { ImageReader.newInstance(any(), any(), any(), any()) }
        verify(exactly = 0) { anyConstructed<H264Encoder>().stop() }
    }

    @Test fun `GPU timeout aborts and defers codec release to GL cleanup`() {
        mockkConstructor(SurfaceTextureEncoderBridge::class)
        val cleanup = slot<() -> Unit>()
        every { anyConstructed<SurfaceTextureEncoderBridge>().start() } throws
            SurfaceTextureEncoderBridge.InitializationTimedOut()
        every { anyConstructed<SurfaceTextureEncoderBridge>().close(capture(cleanup)) } just Runs
        manager.gpuBridgeEnabled = true
        try { manager.start(projection); fail("timeout must not silently reuse borrowed surfaces") }
        catch (expected: SurfaceTextureEncoderBridge.InitializationTimedOut) { }
        assertFalse(manager.isActive())
        verify(exactly = 0) { ImageReader.newInstance(any(), any(), any(), any()) }
        verify(exactly = 0) { anyConstructed<VirtualDisplayManager>().createDisplay(any(), any()) }
        verify(exactly = 0) { anyConstructed<H264Encoder>().stop() }
        cleanup.captured.invoke()
        verify(exactly = 1) { anyConstructed<H264Encoder>().stop() }
    }

    @Test fun `GPU stop releases VirtualDisplay before GL and codec in owner order`() {
        mockkConstructor(SurfaceTextureEncoderBridge::class)
        val cleanup = slot<() -> Unit>()
        every { anyConstructed<SurfaceTextureEncoderBridge>().start() } returns mockk(relaxed = true)
        every { anyConstructed<SurfaceTextureEncoderBridge>().close(capture(cleanup)) } just Runs
        manager.gpuBridgeEnabled = true
        manager.start(projection)
        manager.stop()
        verifyOrder {
            anyConstructed<VirtualDisplayManager>().release()
            anyConstructed<SurfaceTextureEncoderBridge>().close(any())
        }
        verify(exactly = 0) { anyConstructed<H264Encoder>().stop() }
        cleanup.captured.invoke()
        manager.stop()
        verify(exactly = 1) { anyConstructed<H264Encoder>().stop() }
        verify(exactly = 1) { anyConstructed<SurfaceTextureEncoderBridge>().close(any()) }
    }

    private fun planarFixture() {
        val display = (RuntimeEnvironment.getApplication().getSystemService(android.content.Context.DISPLAY_SERVICE) as android.hardware.display.DisplayManager)
            .getDisplay(android.view.Display.DEFAULT_DISPLAY)
        org.robolectric.Shadows.shadowOf(display).apply { setRealWidth(4); setRealHeight(4) }
        manager.planarInputEnabled=true
        every { anyConstructed<H264Encoder>().startPlanar() } just Runs
        every { anyConstructed<H264Encoder>().submitPlanarFrame(any(),any(),any(),any()) } returns true
        every { image.timestamp } returns 1_000_000_000L
    }

    @Test fun `planar capture submits real timestamp without Bitmap or codec Surface draw`() {
        planarFixture(); manager.start(projection); listeners.last().onImageAvailable(reader)
        verify(exactly=1) { anyConstructed<H264Encoder>().submitPlanarFrame(any(),16,4,1_000_000L) }
        verify(exactly=0) { anyConstructed<H264Encoder>().start() }
        verify(exactly=0) { bitmap.copyPixelsFromBuffer(any()) }
        verify(exactly=0) { encoderSurface.lockCanvas(any()) }
        verify(exactly=1) { image.close() }
        assertEquals(1L,qualityMonitor.getStats().renderedFramesTotal)
    }
    @Test fun `duplicate producer timestamp cannot manufacture planar pictures`() {
        planarFixture(); manager.start(projection)
        repeat(2) { listeners.last().onImageAvailable(reader) }
        verify(exactly=1) { anyConstructed<H264Encoder>().submitPlanarFrame(any(),any(),any(),any()) }
        verify(exactly=2) { image.close() }
        assertEquals(1L,qualityMonitor.getStats().captureFramesTotal)
    }
    @Test fun `planar input exhaustion is a raw admission drop rather than rendered or coded picture`() {
        planarFixture()
        every { anyConstructed<H264Encoder>().submitPlanarFrame(any(),any(),any(),any()) } returns false
        manager.start(projection); listeners.last().onImageAvailable(reader)
        val stats=qualityMonitor.getStats()
        assertEquals(1L,stats.encoderInputDropsTotal); assertEquals(0L,stats.renderedFramesTotal)
        assertEquals(0L,stats.totalFrames); assertEquals(0L,stats.captureThrottleDropsTotal)
        verify(exactly=1) { image.close() }
        manager.stop(); assertEquals(0L,qualityMonitor.getStats().encoderInputDropsTotal)
    }
    @Test fun `obsolete planar capture callback cannot submit to a restarted codec`() {
        planarFixture(); manager.start(projection); val previous=listeners.last()
        manager.start(projection); previous.onImageAvailable(reader)
        verify(exactly=0) { reader.acquireLatestImage() }
        verify(exactly=0) { anyConstructed<H264Encoder>().submitPlanarFrame(any(),any(),any(),any()) }
    }
    @Test fun `unsupported planar startup falls back before consuming a projection display`() {
        planarFixture()
        every { anyConstructed<H264Encoder>().startPlanar() } throws IllegalArgumentException("no planar input")
        manager.start(projection); listeners.last().onImageAvailable(reader)
        verify(exactly=1) { anyConstructed<H264Encoder>().start() }
        verify(exactly=1) { anyConstructed<VirtualDisplayManager>().createDisplay(any(),any()) }
        verify(exactly=1) { bitmap.copyPixelsFromBuffer(any()) }
        verify(exactly=0) { anyConstructed<H264Encoder>().submitPlanarFrame(any(),any(),any(),any()) }
    }

    @Test fun `obsolete encoded capture cannot publish under replacement identity`() {
        manager.start(projection)
        val oldCapture = captureToken()
        manager.start(projection)
        val bytes = byteArrayOf(0, 0, 0, 1, 0x65, 0x42)
        emitEncoded(bytes, H264Encoder.FrameMetadata(true, 0, bytes.size), oldCapture,
            java.util.UUID.fromString("00112233-4455-6677-8899-aabbccddeeff"))
        verify(exactly = 0) { wsClient.sendBinary(any()) }
    }

    private fun captureToken(): Any = StreamingManagerImpl::class.java
        .getDeclaredField("captureSession").apply { isAccessible = true }.get(manager)

    private fun packetEpoch(): java.util.UUID? = StreamingManagerImpl::class.java
        .getDeclaredField("encoderCaptureEpoch").apply { isAccessible = true }.get(manager) as java.util.UUID?

    private fun emitEncoded(bytes: ByteArray, metadata: H264Encoder.FrameMetadata,
                            session: Any = captureToken(), epoch: java.util.UUID? = packetEpoch()) {
        // Exercise the manager's codec-output boundary without substituting a
        // decoder or claiming Robolectric can execute a device's native OMX codec.
        val callback = StreamingManagerImpl::class.java.getDeclaredMethod(
            "onFrameReady", ByteArray::class.java, H264Encoder.FrameMetadata::class.java,
            Any::class.java, java.util.UUID::class.java, Long::class.javaPrimitiveType,
        )
        callback.isAccessible = true
        callback.invoke(manager, bytes, metadata, session, epoch, System.currentTimeMillis())
    }
}
