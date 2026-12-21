package com.sphereplatform.agent.streaming

import android.graphics.PixelFormat
import android.media.ImageReader
import android.os.Build
import timber.log.Timber

/**
 * On Android 9 x86 a fresh reader per viewer can strand one sync_fence per
 * disconnect. Keep one empty, detached queue for the current display only.
 * The manager serializes this slot with its capture lifecycle. No encoder,
 * listener, thread, acquired image or bitmap is retained here.
 */
internal class DetachedReaderSlot {
    private class Entry(val reader: ImageReader, val display: VirtualDisplayManager)
    private var held: Entry? = null

    /** Takes ownership after detaching the display and retiring the old listener. */
    fun retire(reader: ImageReader?, display: VirtualDisplayManager?) {
        clear()
        if (reader == null) return
        if (display != null && drain(reader)) {
            held = Entry(reader, display)
        } else {
            release(reader)
        }
    }

    /** A late buffer can arrive while a producer processes the asynchronous detach. */
    fun take(display: VirtualDisplayManager?, width: Int, height: Int): ImageReader? {
        val entry = held ?: return null
        held = null
        val reader = entry.reader
        val compatible = entry.display === display && runCatching {
            reader.width == width && reader.height == height &&
                reader.imageFormat == PixelFormat.RGBA_8888 && reader.surface.isValid
        }.getOrDefault(false)
        if (compatible && drain(reader)) return reader
        release(reader)
        return null
    }

    fun clear() {
        val entry = held ?: return
        held = null
        release(entry.reader)
    }

    private fun drain(reader: ImageReader): Boolean {
        if (Build.VERSION.SDK_INT != Build.VERSION_CODES.P) return false
        return try {
            // acquireLatestImage also disposes of older queued images. Never inspect their pixels.
            reader.acquireLatestImage()?.close()
            reader.discardFreeBuffers()
            true
        } catch (failure: RuntimeException) {
            Timber.w(failure, "Discarding an unavailable display queue")
            false
        }
    }

    private fun release(reader: ImageReader) {
        try {
            reader.close()
        } catch (failure: RuntimeException) {
            Timber.w(failure, "Could not close the retired display queue")
        }
    }

    companion object {
        fun supported(api: Int, abis: Array<out String>?): Boolean =
            api == Build.VERSION_CODES.P && abis?.any { it == "x86" || it == "x86_64" } == true
    }
}
