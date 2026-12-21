package com.sphereplatform.agent.streaming

import android.media.projection.MediaProjection

/**
 * Orchestrates H.264 encoding pipeline.
 * Implemented in SPLIT-2 (MediaCodec). This interface decouples
 * ScreenCaptureService from the encoder so SPLIT-1 compiles independently.
 */
interface StreamingManager {
    /** Start capture+encoding pipeline using the granted [projection]. */
    fun start(projection: MediaProjection)

    /** Prepare a single display without consuming frames. No token is persisted. */
    fun prepareStandby(projection: MediaProjection): Unit = error("projection_standby_unavailable")
    fun pauseDelivery(): Unit = error("projection_pause_unavailable")
    fun resumeDelivery(): Unit = error("projection_resume_unavailable")
    fun onCaptureFailure(listener: (() -> Unit)?) {}

    /** Stop the pipeline and release all resources. */
    fun stop()

    /** Returns true when a streaming session is currently active. */
    fun isActive(): Boolean

    /** Returns stage-specific counters for the current stream, if available. */
    fun getQualityStats(): StreamQualityMonitor.StreamStats? = null

    /** Device-wide persisted source preferences; changing them never replaces capture. */
    fun getStreamQuality(): StreamQualitySnapshot? = null
    /** Immutable, nonblocking snapshot for the WebSocket heartbeat reader. */
    fun getStreamQualityTelemetry(): StreamQualitySnapshot? = null
    fun configureStreamQuality(settings: StreamQualitySettings): StreamQualitySnapshot? = null

    /** MediaCodec ceiling used by the encoded RTP adapter. */
    fun encodedProfileLevelId(): String = "42e01f"
    fun encodedRateLimits(): Pair<Int, Int> = 4_000_000 to 30
    fun encodedInitialBitrate(): Int = 2_000_000
    /** Bounded asynchronous handoff from the WebRTC encoder callback. */
    fun onDirectRateEstimate(owner: Any, capture: CaptureInputSession, bitrate: Int, fps: Int) {}

    /** Notify an active stream that a new viewer needs codec configuration and a keyframe. */
    fun onViewerConnected() {}

    /** Native RTP sync request; does not create demand for duplicate WS bytes. */
    fun requestDirectKeyFrame() {}

    /** Map one whole live gesture; inactive/resized capture returns null. */
    fun mapStreamPoints(points: List<StreamPoint>): List<StreamPoint>? = null

    /** Valid only while the same capture and physical display remain current. */
    fun getInputSession(): CaptureInputSession? = null

    /** One synchronous invalidation listener; must not perform IO or wait for cleanup. */
    fun setInputInvalidationListener(listener: (() -> Unit)?) {}

    /** One read-only subscriber to the existing encoder; never creates a capture or codec. */
    fun attachEncodedViewer(owner: Any, consume: (EncodedCaptureFrame) -> Unit): CaptureInputSession? = null

    /** Exact-owner removal: a late peer close cannot detach its replacement. */
    fun detachEncodedViewer(owner: Any) {}

    /** Lock-free fence for encoder/native callbacks, including same-size capture restarts. */
    fun isEncodedViewerCurrent(owner: Any, capture: CaptureInputSession): Boolean = false

    /** Exact current peer/capture may renew only the bounded duplicate-video lease. */
    fun renewLegacyVideoDelivery(owner: Any, capture: CaptureInputSession, enabled: Boolean, ttlMs: Int): Boolean = false
}
