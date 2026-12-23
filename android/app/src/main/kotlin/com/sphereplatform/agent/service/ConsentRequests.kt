package com.sphereplatform.agent.service

import android.Manifest
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import android.os.SystemClock
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import androidx.core.content.ContextCompat
import com.sphereplatform.agent.R
import com.sphereplatform.agent.ui.SetupActivity
import com.sphereplatform.agent.streaming.RememberedViewing
import com.sphereplatform.agent.streaming.ScreenCaptureRequestActivity
import dagger.hilt.android.qualifiers.ApplicationContext
import javax.inject.Inject
import javax.inject.Singleton

/**
 * Only a tap in the foreground can initiate a system prompt. A remote request
 * can highlight the matching entry and post a short-lived navigation link.
 * No token, projection permission or VPN operation is carried by that link.
 */
@Singleton
class ConsentRequests @Inject constructor(@ApplicationContext private val context: Context) {
    enum class Kind(val id: Int, val title: Int, val action: Int) {
        SCREEN(1021, R.string.dashboard_screen_request, R.string.dashboard_screen_action),
        VPN(1022, R.string.dashboard_vpn_request, R.string.dashboard_vpn_action),
    }

    private val pending = mutableMapOf<Kind, Long>()

    @Synchronized
    fun isPending(kind: Kind): Boolean {
        val deadline = pending[kind] ?: return false
        if (deadline > SystemClock.elapsedRealtime()) return true
        clear(kind)
        return false
    }

    @Synchronized
    fun clear(kind: Kind) {
        if (pending.remove(kind) != null) {
            runCatching { NotificationManagerCompat.from(context).cancel(kind.id) }
        }
    }

    fun clearAll() = Kind.values().forEach { clear(it) }

    @Synchronized
    fun request(kind: Kind) {
        if (isPending(kind)) return
        pending[kind] = SystemClock.elapsedRealtime() + TIMEOUT_MS
        if (Build.VERSION.SDK_INT >= 33 && ContextCompat.checkSelfPermission(
                context, Manifest.permission.POST_NOTIFICATIONS
            ) != PackageManager.PERMISSION_GRANTED) return
        try {
            val notifications = NotificationManagerCompat.from(context)
            if (!notifications.areNotificationsEnabled()) return
            val text = context.notificationContext()
            if (Build.VERSION.SDK_INT >= 26) {
                notifications.createNotificationChannel(NotificationChannel(
                    CHANNEL, text.getString(R.string.dashboard_approval_channel), NotificationManager.IMPORTANCE_HIGH,
                ))
            }
            val open = PendingIntent.getActivity(
                context, kind.id,
                if (kind == Kind.SCREEN) {
                    Intent(context, ScreenCaptureRequestActivity::class.java)
                        .setAction(RememberedViewing.REVIEW).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                } else {
                    Intent(context, SetupActivity::class.java).addFlags(
                        Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP
                    )
                },
                PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
            )
            notifications.notify(kind.id, NotificationCompat.Builder(context, CHANNEL)
                .setSmallIcon(R.drawable.ic_status_sphere)
                .setPriority(NotificationCompat.PRIORITY_HIGH)
                .setContentTitle(text.getString(kind.title))
                .setContentText(text.getString(kind.action))
                .setStyle(NotificationCompat.BigTextStyle().bigText(text.getString(kind.action)))
                .setAutoCancel(true)
                .setOnlyAlertOnce(true)
                .setTimeoutAfter(TIMEOUT_MS)
                .setContentIntent(open)
                .build())
        } catch (_: RuntimeException) {
            // OEM notification restrictions must not disconnect the management socket.
        }
    }

    private companion object {
        const val CHANNEL = "agent_consent"
        const val TIMEOUT_MS = 60_000L
    }
}
