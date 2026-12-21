package com.sphereplatform.agent.streaming

import com.sphereplatform.agent.service.AgentHealth
import android.app.Activity
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.Service
import android.content.Intent
import android.media.projection.MediaProjection
import android.media.projection.MediaProjectionManager
import android.os.Build
import androidx.core.app.NotificationCompat
import androidx.core.app.ServiceCompat
import com.sphereplatform.agent.R
import dagger.hilt.android.AndroidEntryPoint
import timber.log.Timber
import javax.inject.Inject

/**
 * Foreground service that holds the MediaProjection token for the duration
 * of the screen-capture session. Delegates encoding to [StreamingManager].
 *
 * Start via [ScreenCaptureRequestActivity] — never start this service directly
 * without a valid result code / data from MediaProjectionManager.
 */
@AndroidEntryPoint
class ScreenCaptureService : Service() {

    companion object {
        const val ACTION_START = "action.START_CAPTURE"
        const val ACTION_STOP = "action.STOP_CAPTURE"
        const val EXTRA_RESULT_CODE = "result_code"
        const val EXTRA_RESULT_DATA = "result_data"
        const val NOTIFICATION_ID = 1001

        private const val CHANNEL_ID = "screen_capture"
    }

    @Inject lateinit var health: AgentHealth
    @Inject lateinit var streamingManager: StreamingManager

    private var mediaProjection: MediaProjection? = null

    private val mediaProjectionManager by lazy {
        getSystemService(MEDIA_PROJECTION_SERVICE) as MediaProjectionManager
    }

    // -------------------------------------------------------------------------
    // Lifecycle
    // -------------------------------------------------------------------------

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        when (intent?.action) {
            ACTION_START -> handleStart(intent)
            ACTION_STOP -> handleStop()
        }
        return START_NOT_STICKY
    }

    private fun handleStart(intent: Intent) {
        // Reconnect recovery can redeliver start_stream while this projection is
        // still healthy. MediaProjection consent is session-scoped, so restarting
        // here would tear down the working encoder and demand a new user grant.
        if (streamingManager.isActive()) {
            Timber.i("ScreenCaptureService: ignoring duplicate start while capture is active")
            return
        }

        val resultCode = intent.getIntExtra(EXTRA_RESULT_CODE, Activity.RESULT_CANCELED)
        val resultData = intent.getParcelableExtra<Intent>(EXTRA_RESULT_DATA)
        if (resultCode != Activity.RESULT_OK || resultData == null) {
            Timber.e("ScreenCaptureService: missing result data, stopping")
            stopSelf()
            return
        }
        try {
            ServiceCompat.startForeground(this, NOTIFICATION_ID, buildNotification(),
                if (Build.VERSION.SDK_INT >= 29) android.content.pm.ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PROJECTION else 0)
            val projection = checkNotNull(mediaProjectionManager.getMediaProjection(resultCode, resultData))
            mediaProjection = projection
            projection.registerCallback(projectionCallback, null)
            streamingManager.start(projection)
            if (streamingManager.isActive()) health.mark(AgentHealth.Event.CAPTURE_ON)
            else { health.mark(AgentHealth.Event.CAPTURE_FAILED); handleStop() }
        } catch (error: RuntimeException) {
            // The grant may already be revoked. Never retry a one-shot token.
            health.mark(AgentHealth.Event.CAPTURE_FAILED)
            Timber.w("Projection unavailable (%s)", error.javaClass.simpleName)
            handleStop()
        }
    }

    private fun handleStop() {
        releaseProjection()
        stopSelf()
    }

    override fun onDestroy() {
        releaseProjection()
        super.onDestroy()
    }

    private fun releaseProjection() {
        val projection = mediaProjection
        mediaProjection = null
        if (projection != null) {
            if (streamingManager.isActive()) health.mark(AgentHealth.Event.CAPTURE_OFF)
            runCatching { streamingManager.stop() }
        }
        runCatching { projection?.unregisterCallback(projectionCallback) }
        runCatching { projection?.stop() }
        ServiceCompat.stopForeground(this, ServiceCompat.STOP_FOREGROUND_REMOVE)
    }

    // -------------------------------------------------------------------------
    // MediaProjection callback — system-initiated stop (e.g. user taps Stop)
    // -------------------------------------------------------------------------

    private val projectionCallback = object : MediaProjection.Callback() {
        override fun onStop() {
            Timber.d("ScreenCaptureService: MediaProjection stopped by system")
            if (mediaProjection != null) handleStop()
        }
    }

    // -------------------------------------------------------------------------
    // Notification
    // -------------------------------------------------------------------------

    private fun buildNotification(): Notification {
        if (Build.VERSION.SDK_INT >= 26) {
            getSystemService(NotificationManager::class.java).createNotificationChannel(
                NotificationChannel(CHANNEL_ID, getString(R.string.dashboard_capture_channel), NotificationManager.IMPORTANCE_LOW)
            )
        }

        return NotificationCompat.Builder(this, CHANNEL_ID)
            .setSmallIcon(R.drawable.ic_screen_share)
            .setContentTitle("Sphere Platform")
            .setContentText(getString(R.string.dashboard_capture_live))
            .addAction(R.drawable.ic_screen_share, getString(R.string.dashboard_capture_stop), android.app.PendingIntent.getService(
                this, 12, Intent(this, ScreenCaptureService::class.java).setAction(ACTION_STOP),
                android.app.PendingIntent.FLAG_UPDATE_CURRENT or android.app.PendingIntent.FLAG_IMMUTABLE))
            .setOngoing(true)
            .build()
    }

    override fun onBind(intent: Intent?) = null
}
