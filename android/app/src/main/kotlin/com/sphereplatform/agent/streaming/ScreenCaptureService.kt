package com.sphereplatform.agent.streaming

import android.Manifest
import android.app.Activity
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.content.pm.ServiceInfo
import android.media.projection.MediaProjection
import android.media.projection.MediaProjectionManager
import android.os.Build
import android.os.Handler
import android.os.Looper
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import androidx.core.app.ServiceCompat
import androidx.core.content.ContextCompat
import com.sphereplatform.agent.R
import com.sphereplatform.agent.service.AgentHealth
import com.sphereplatform.agent.service.ConsentRequests
import com.sphereplatform.agent.service.notificationContext
import com.sphereplatform.agent.ui.SetupActivity
import dagger.hilt.android.AndroidEntryPoint
import java.util.concurrent.atomic.AtomicBoolean
import javax.inject.Inject
import timber.log.Timber

/** Owns exactly one locally approved, visible MediaProjection session. */
@AndroidEntryPoint
class ScreenCaptureService : Service() {
    companion object {
        const val ACTION_START = "action.START_CAPTURE"
        const val ACTION_STOP = "action.STOP_CAPTURE"
        const val EXTRA_RESULT_CODE = "result_code"
        const val EXTRA_RESULT_DATA = "result_data"
        const val EXTRA_CONTINUOUS = "allow_viewer_reconnect"
        const val EXTRA_REQUEST = "request_epoch"
        const val NOTIFICATION_ID = 1001
        const val CHANNEL_ID = "screen_capture"

        fun notificationsAvailable(context: Context): Boolean = runCatching {
            val notifications = NotificationManagerCompat.from(context)
            notifications.areNotificationsEnabled() && (Build.VERSION.SDK_INT < 26 ||
                notifications.getNotificationChannel(CHANNEL_ID)?.importance != NotificationManager.IMPORTANCE_NONE)
        }.getOrDefault(false)
    }

    @Inject lateinit var health: AgentHealth
    @Inject lateinit var streamingManager: StreamingManager
    @Inject lateinit var session: ScreenShareSession
    @Inject lateinit var consent: ConsentRequests

    private val main by lazy { Handler(Looper.getMainLooper()) }
    private val queued = AtomicBoolean()
    private var projection: MediaProjection? = null
    private var owner: Any? = null
    private var ongoing = false

    override fun onBind(intent: Intent?) = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        when (intent?.action) {
            ACTION_START -> handleStart(intent)
            ACTION_STOP -> end()
            else -> if (projection == null) stopSelf()
        }
        // Never replay an intent carrying a MediaProjection token.
        return START_NOT_STICKY
    }

    @Suppress("DEPRECATION")
    private fun handleStart(intent: Intent) {
        if (projection != null || streamingManager.isActive()) return
        val code = intent.getIntExtra(EXTRA_RESULT_CODE, Activity.RESULT_CANCELED)
        val data = intent.getParcelableExtra<Intent>(EXTRA_RESULT_DATA)
        if (code != Activity.RESULT_OK || data == null) {
            stopSelf()
            return
        }
        ongoing = intent.getBooleanExtra(EXTRA_CONTINUOUS, false)
        val identity = Any()
        try {
            ensureChannel()
            if (ongoing && !notificationsAvailable(this)) {
                Timber.w("Capture standby requires visible notifications")
                stopSelf()
                return
            }
            val manager = getSystemService(MEDIA_PROJECTION_SERVICE) as MediaProjectionManager
            ServiceCompat.startForeground(this, NOTIFICATION_ID, notification(R.string.capture_starting),
                if (Build.VERSION.SDK_INT >= 29) ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PROJECTION else 0)
            val mode = if (ongoing) ScreenShareSession.Mode.UNTIL_STOPPED else ScreenShareSession.Mode.ONCE
            val epoch = intent.getLongExtra(EXTRA_REQUEST, -1L)
            if (!session.attach(identity, mode, epoch) { scheduleUpdate(identity) }) {
                end()
                return
            }
            owner = identity
            consent.clear(ConsentRequests.Kind.SCREEN)
            val grant = checkNotNull(manager.getMediaProjection(code, data))
            projection = grant
            grant.registerCallback(projectionCallback, main)
            streamingManager.onCaptureFailure {
                main.post { if (owner === identity) fail("capture_output_unavailable") }
            }
            if (ongoing) {
                streamingManager.prepareStandby(grant)
                health.mark(AgentHealth.Event.CAPTURE_READY)
                publish(R.string.capture_waiting)
                update(identity)
            } else {
                if (session.next(identity, false) != ScreenShareSession.Next.SEND) {
                    end()
                    return
                }
                streamingManager.start(grant)
                check(streamingManager.isActive())
                health.mark(AgentHealth.Event.CAPTURE_ON)
                publish(R.string.dashboard_capture_live)
            }
        } catch (failure: Exception) {
            fail(failure.javaClass.simpleName)
        } finally {
            intent.removeExtra(EXTRA_RESULT_DATA)
        }
    }

    /** Serialize codec changes on the main looper. A queued START can never override a later STOP. */
    private fun scheduleUpdate(identity: Any) {
        if (queued.compareAndSet(false, true)) main.post {
            queued.set(false)
            update(identity)
        }
    }

    private fun update(identity: Any) {
        if (owner !== identity || projection == null) return
        try {
            if (ongoing && !notificationsAvailable(this)) {
                end()
                return
            }
            when (session.next(identity, streamingManager.isActive())) {
                ScreenShareSession.Next.SEND -> {
                    publish(R.string.dashboard_capture_live)
                    streamingManager.resumeDelivery()
                    check(streamingManager.isActive())
                    health.mark(AgentHealth.Event.CAPTURE_ON)
                }
                ScreenShareSession.Next.PAUSE -> {
                    streamingManager.pauseDelivery()
                    check(!streamingManager.isActive())
                    health.mark(AgentHealth.Event.CAPTURE_PAUSED)
                    publish(R.string.capture_waiting)
                }
                ScreenShareSession.Next.END -> end()
                ScreenShareSession.Next.KEEP -> Unit
            }
        } catch (failure: Exception) {
            fail(failure.javaClass.simpleName)
        }
    }

    private fun fail(reason: String) {
        Timber.w("Screen session unavailable (%s)", reason)
        health.mark(AgentHealth.Event.CAPTURE_FAILED)
        end()
    }

    private fun end() {
        releaseProjection()
        stopSelf()
    }

    override fun onDestroy() {
        releaseProjection()
        super.onDestroy()
    }

    private fun releaseProjection() {
        val grant = projection
        projection = null
        owner?.let { token ->
            owner = null
            session.detach(token)
            streamingManager.onCaptureFailure(null)
            runCatching { streamingManager.stop() }
            if (grant != null) health.mark(AgentHealth.Event.CAPTURE_OFF)
        }
        runCatching { grant?.unregisterCallback(projectionCallback) }
        runCatching { grant?.stop() }
        ServiceCompat.stopForeground(this, ServiceCompat.STOP_FOREGROUND_REMOVE)
    }

    private val projectionCallback = object : MediaProjection.Callback() {
        override fun onStop() {
            if (projection != null) end()
        }
    }

    private fun ensureChannel() {
        if (Build.VERSION.SDK_INT >= 26) {
            getSystemService(NotificationManager::class.java).createNotificationChannel(
                NotificationChannel(CHANNEL_ID, notificationContext().getString(R.string.dashboard_capture_channel),
                    NotificationManager.IMPORTANCE_LOW),
            )
        }
    }

    private fun publish(label: Int) {
        if (Build.VERSION.SDK_INT >= 33 && ContextCompat.checkSelfPermission(
                this, Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED) {
            check(!ongoing)
            return
        }
        NotificationManagerCompat.from(this).notify(NOTIFICATION_ID, notification(label))
    }

    private fun notification(label: Int): Notification {
        val text = notificationContext()
        val flags = PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        val stop = PendingIntent.getService(this, 12,
            Intent(this, ScreenCaptureService::class.java).setAction(ACTION_STOP), flags)
        val open = PendingIntent.getActivity(this, 13, Intent(this, SetupActivity::class.java)
            .addFlags(Intent.FLAG_ACTIVITY_CLEAR_TOP or Intent.FLAG_ACTIVITY_SINGLE_TOP), flags)
        return NotificationCompat.Builder(this, CHANNEL_ID)
            .setSmallIcon(R.drawable.ic_screen_share)
            .setContentTitle(text.getString(R.string.capture_title))
            .setContentText(text.getString(label))
            .setStyle(NotificationCompat.BigTextStyle().bigText(text.getString(label)))
            .setContentIntent(open)
            .addAction(R.drawable.ic_screen_share, text.getString(R.string.dashboard_capture_stop), stop)
            .setForegroundServiceBehavior(NotificationCompat.FOREGROUND_SERVICE_IMMEDIATE)
            .setOnlyAlertOnce(true)
            .setCategory(NotificationCompat.CATEGORY_SERVICE)
            .setOngoing(true)
            .build()
    }
}
