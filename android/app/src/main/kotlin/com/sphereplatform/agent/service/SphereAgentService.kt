package com.sphereplatform.agent.service

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.Binder
import android.os.Build
import android.os.IBinder
import androidx.core.app.NotificationCompat
import androidx.core.app.ServiceCompat
import androidx.core.content.ContextCompat
import com.sphereplatform.agent.R
import com.sphereplatform.agent.commands.AdbActionExecutor
import com.sphereplatform.agent.commands.DeviceCommandHandler
import com.sphereplatform.agent.network.NetworkChangeHandler
import com.sphereplatform.agent.ws.SphereWebSocketClient
import dagger.hilt.android.AndroidEntryPoint
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.cancel
import kotlinx.coroutines.launch
import javax.inject.Inject

/**
 * SphereAgentService — основной Foreground Service агента.
 *
 * Жизненный цикл:
 * - onCreate: регистрирует CommandDispatcher, NetworkChangeHandler, запускает WS
 * - onStartCommand: START_STICKY — перезапуск после kill системой
 * - onDestroy: корректный stop WS + root session
 */
@AndroidEntryPoint
class SphereAgentService : Service() {

    companion object {
        const val NOTIFICATION_ID = 1
        @Volatile
        var running: Boolean = false
            private set
        private const val CHANNEL_ID = "sphere_agent"

        fun start(context: Context) {
            if (running) return
            ContextCompat.startForegroundService(
                context,
                Intent(context, SphereAgentService::class.java)
            )
        }

        fun stop(context: Context) {
            context.stopService(Intent(context, SphereAgentService::class.java))
        }
    }

    @Inject lateinit var health: AgentHealth
    @Inject lateinit var wsClient: SphereWebSocketClient
    @Inject lateinit var commandHandler: DeviceCommandHandler
    @Inject lateinit var networkChangeHandler: NetworkChangeHandler
    @Inject lateinit var adbActions: AdbActionExecutor
    @Inject lateinit var appScope: CoroutineScope
    @Inject lateinit var configWatchdog: ConfigWatchdog

    /**
     * FIX D1: Service-scoped CoroutineScope — отменяется в onDestroy().
     * appScope (application-level) НЕ отменяется при рестарте сервиса →
     * корутины WS connect, configWatchdog, heartbeat дублируются.
     * serviceScope гарантирует чистую остановку всех фоновых задач.
     */
    private val serviceScope = CoroutineScope(kotlinx.coroutines.SupervisorJob() + Dispatchers.Default)

    private val binder = LocalBinder()

    override fun onCreate() {
        super.onCreate()
        val notification = buildNotification()
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.UPSIDE_DOWN_CAKE) {
            ServiceCompat.startForeground(
                this,
                NOTIFICATION_ID,
                notification,
                ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE,
            )
        } else {
            startForeground(NOTIFICATION_ID, notification)
        }

        // 1. Регистрируем callbacks ПЕРЕД подключением (иначе пропустим onConnected)
        health.mark(AgentHealth.Event.START)
        commandHandler.start()

        // 2. Мониторинг сети
        networkChangeHandler.register()

        // 3. Circuit breaker hook — запрашиваем настроенный config endpoint
        wsClient.onCircuitBreakerOpen = {
            serviceScope.launch(Dispatchers.IO) { configWatchdog.forceCheck() }
        }

        // 4. Запускаем WS-подключение (reconnect loop)
        serviceScope.launch {
            wsClient.connect()
        }

        // 5. ConfigWatchdog — локальные кандидаты при старте, затем HTTP CONFIG_URL.
        //    Новые маршруты сохраняются без разрыва подтверждённого WS.
        serviceScope.launch(Dispatchers.IO) {
            configWatchdog.run()
        }

        // 6. Ask Android for best-effort recovery after process eviction.
        ServiceWatchdog.schedule(this)
        running = true
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        // START_STICKY: Android перезапустит сервис с null intent если будет убит системой
        return START_STICKY
    }

    private fun buildNotification(): Notification {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            val manager = getSystemService(NotificationManager::class.java)
            val channel = NotificationChannel(
                CHANNEL_ID,
                getString(R.string.notification_channel_name),
                NotificationManager.IMPORTANCE_LOW
            ).apply {
                description = getString(R.string.dashboard_battery)
                setShowBadge(false)
            }
            manager.createNotificationChannel(channel)
        }

        return NotificationCompat.Builder(this, CHANNEL_ID)
            .setSmallIcon(R.drawable.ic_status_sphere)
            .setContentTitle(getString(R.string.app_name))
            .setOnlyAlertOnce(true)
            .setContentText(notificationContext().getString(R.string.notification_content))
            .setContentIntent(android.app.PendingIntent.getActivity(
                this, 1, Intent(this, com.sphereplatform.agent.ui.SetupActivity::class.java)
                    .addFlags(Intent.FLAG_ACTIVITY_CLEAR_TOP or Intent.FLAG_ACTIVITY_SINGLE_TOP),
                android.app.PendingIntent.FLAG_UPDATE_CURRENT or android.app.PendingIntent.FLAG_IMMUTABLE,
            ))
            .setOngoing(true)
            .setPriority(NotificationCompat.PRIORITY_LOW)
            .setCategory(NotificationCompat.CATEGORY_SERVICE)
            .setSilent(true)
            .build()
    }

    override fun onBind(intent: Intent?): IBinder = binder

    override fun onDestroy() {
        running = false
        health.mark(AgentHealth.Event.STOP)
        // FIX D1: Отменяем все service-scoped корутины (WS, configWatchdog, heartbeat)
        serviceScope.cancel()
        // FIX D1: Отменяем heartbeat watchdog loop в CommandDispatcher
        commandHandler.dispatcher.stop()
        configWatchdog.stop()
        // FIX AUDIT-2.7: Корректная отписка NetworkCallback
        networkChangeHandler.unregister()
        wsClient.disconnect()
        adbActions.closeRootSession()
        super.onDestroy()
    }

    inner class LocalBinder : Binder() {
        fun getService(): SphereAgentService = this@SphereAgentService
    }
}
