package com.sphereplatform.agent.streaming

import android.media.MediaCodecList
import android.media.MediaFormat
import android.os.Build

/**
 * Lollipop's original Google software encoder can reject CBR and fail after
 * configure() for 720p. Select a bounded size before creating the input mapper.
 * Never downgrade hardware codecs or newer software encoders by OS version alone.
 */
internal object LegacyAvc {
    const val CODEC = "OMX.google.h264.encoder"
    const val FPS = 24
    const val INITIAL = 384_000
    const val MIN = 128_000
    const val MAX = 512_000

    fun applies(api: Int, encoders: List<String>) =
        api in 21..22 && encoders.isNotEmpty() && encoders.all { it == CODEC }

    fun required(): Boolean {
        if (Build.VERSION.SDK_INT >= 23) return false
        return runCatching {
            val names = MediaCodecList(MediaCodecList.REGULAR_CODECS).codecInfos.filter { codec ->
                codec.isEncoder && codec.supportedTypes.any { it.equals(MediaFormat.MIMETYPE_VIDEO_AVC, true) }
            }.map { it.name }
            applies(Build.VERSION.SDK_INT, names)
        }.getOrDefault(false)
    }

    // Both dimensions must be multiples of 16 on this encoder.
    fun fit(config: VirtualDisplayManager.DisplayConfig) = if (config.width > config.height)
        config.copy(width = 400, height = 224) else config.copy(width = 224, height = 400)
}
