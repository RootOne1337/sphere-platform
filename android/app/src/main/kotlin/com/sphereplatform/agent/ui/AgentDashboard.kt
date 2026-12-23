package com.sphereplatform.agent.ui

import android.Manifest
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.Color
import android.net.Uri
import android.net.VpnService
import android.os.Build
import android.os.PowerManager
import android.os.SystemClock
import android.provider.Settings
import android.system.Os
import android.system.OsConstants
import android.view.View
import android.view.ViewGroup
import android.widget.Button
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.TextView
import android.widget.Toast
import androidx.appcompat.app.AppCompatActivity
import androidx.core.app.NotificationManagerCompat
import androidx.core.content.ContextCompat
import androidx.core.view.isVisible
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.lifecycleScope
import androidx.lifecycle.repeatOnLifecycle
import com.google.android.material.dialog.MaterialAlertDialogBuilder
import com.sphereplatform.agent.BuildConfig
import com.sphereplatform.agent.R
import com.sphereplatform.agent.root.RootCheck
import com.sphereplatform.agent.service.ConsentRequests
import com.sphereplatform.agent.service.ConsentRequests.Kind
import com.sphereplatform.agent.service.SphereAgentService
import com.sphereplatform.agent.store.AuthTokenStore
import com.sphereplatform.agent.streaming.ScreenCaptureRequestActivity
import com.sphereplatform.agent.streaming.RememberedViewing
import com.sphereplatform.agent.streaming.ScreenCaptureService
import com.sphereplatform.agent.streaming.ScreenShareSession
import com.sphereplatform.agent.streaming.StreamingManager
import com.sphereplatform.agent.vpn.AppScopedVpnClient
import com.sphereplatform.agent.vpn.AppVpnConsentActivity
import com.sphereplatform.agent.ws.SphereWebSocketClient
import java.util.UUID
import javax.inject.Inject
import kotlin.math.roundToInt
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put

/** Owned by one Activity. Never starts capture or requests privileged access on attach. */
class AgentDashboard @Inject constructor(
    private val socket: SphereWebSocketClient,
    private val auth: AuthTokenStore,
    private val tunnel: AppScopedVpnClient,
    private val stream: StreamingManager,
    private val sharing: ScreenShareSession,
    private val consent: ConsentRequests,
    private val diagnostics: javax.inject.Provider<AgentDiagnostics>,
) {
    private lateinit var activity: AppCompatActivity
    private lateinit var notificationRow: TextView
    private lateinit var powerRow: TextView
    private lateinit var tunnelRow: TextView
    private lateinit var screenRow: TextView
    private lateinit var rootRow: TextView
    private lateinit var serviceValue: TextView
    private var lastAttempt = SystemClock.elapsedRealtime()
    private var lastOnline = false
    private var routeRevision = -1L
    private var rootChecking = false
    internal val exit = DashboardExit()
    private var permissionReady = false
    private var checkingTunnel = false
    private var shareAfterNotifications = false
    private var retainedVpnState = false
    private val supportsTunnel get() = BuildConfig.APP_SCOPED_VPN_CANARY && Build.VERSION.SDK_INT >= 23
    private val packageUri get() = Uri.fromParts("package", activity.packageName, null)
    private fun <T : View> view(id: Int): T = activity.findViewById(id)
    private fun dp(value: Int) = (value * activity.resources.displayMetrics.density).roundToInt()

    fun display(owner: AppCompatActivity, notifications: () -> Unit, firstOpen: () -> Unit) {
        activity = owner
        owner.setContentView(R.layout.agent_home)
        view<TextView>(R.id.agentVersion).text = owner.getString(R.string.agent_build, BuildConfig.VERSION_NAME, BuildConfig.VERSION_CODE)
        view<TextView>(R.id.deviceModel).text = deviceLabel(Build.MANUFACTURER, Build.MODEL)
            ?: owner.getString(R.string.dashboard_device)
        view<View>(R.id.appSettings).setOnClickListener { appSettings() }
        view<View>(R.id.showDiagnostics).setOnClickListener { diagnostics.get().show(owner) }
        view<View>(R.id.compatNote).isVisible = Build.VERSION.SDK_INT < 23
        arrange()
        detail(R.string.dashboard_os).text = owner.getString(R.string.agent_os, Build.VERSION.RELEASE, Build.VERSION.SDK_INT)
        detail(R.string.dashboard_abi).text = Build.SUPPORTED_ABIS.firstOrNull() ?: Build.CPU_ABI
        val page = runCatching { Os.sysconf(OsConstants._SC_PAGESIZE) }.getOrNull()
        detail(R.string.dashboard_page).text = if (page != null && page > 0) {
            owner.getString(R.string.dashboard_kb, page / 1024L)
        } else owner.getString(R.string.dashboard_unknown)
        serviceValue = detail(R.string.dashboard_service)
        screenRow = row(R.drawable.home_screen, R.string.dashboard_screen) {
            when {
                sharing.isOpen() || stream.isActive() || RememberedViewing.enabled(activity, auth) ->
                    manageScreenAccess()
                socket.isConnected -> enableWebViewing(notifications)
                else -> Toast.makeText(owner, R.string.dashboard_offline, Toast.LENGTH_SHORT).show()
            }
        }
        notificationRow = row(R.drawable.home_bell, R.string.dashboard_notifications) {
            notificationSettings(notifications, forSharing = false)
        }
        powerRow = row(R.drawable.home_power, R.string.dashboard_battery) {
            if (Build.VERSION.SDK_INT >= 23 && !powerExempt()) {
                open(Intent(Settings.ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS))
            } else appSettings()
        }
        tunnelRow = row(R.drawable.home_shield, R.string.dashboard_vpn, supportsTunnel) {
            consent.clear(Kind.VPN)
            if (!permissionReady) open(Intent(activity, AppVpnConsentActivity::class.java))
            else {
                val issue = tunnelState() == TunnelHealth.UNCONFIRMED
                MaterialAlertDialogBuilder(activity).setTitle(R.string.dashboard_vpn)
                    .setMessage(if (issue) R.string.dashboard_vpn_issue else R.string.dashboard_vpn_explain)
                    .setPositiveButton(R.string.dashboard_check) { _, _ -> activity.lifecycleScope.launch { checkTunnel() } }
                    .setNegativeButton(android.R.string.cancel, null).create().showFor(activity)
            }
        }
        rootRow = row(R.drawable.home_root, R.string.dashboard_root) { confirmRootCheck() }
        rootRow.label(R.string.dashboard_root_hint)
        view<Button>(R.id.reconnect).setOnClickListener {
            if (!socket.isConnected || !SphereAgentService.running) {
                lastAttempt = SystemClock.elapsedRealtime()
                if (SphereAgentService.running) socket.forceReconnectNow() else startService()
                render()
            }
        }
        startService()
        owner.lifecycleScope.launch {
            owner.repeatOnLifecycle(Lifecycle.State.RESUMED) {
                refreshPermissions()
                if (permissionReady && tunnel.snapshots.value == null) launch {
                    // A leftover guard is not a request to bind a second process.
                    // Restorable profiles already have their own startup observer.
                    retainedVpnState = withContext(Dispatchers.IO) { tunnel.hasLocalState() }
                    renderTunnel()
                }
                while (isActive) {
                    render()
                    if (lastOnline && owner.hasWindowFocus() && !sharing.isOpen() && !stream.isActive()) firstOpen()
                    delay(if (lastOnline && !checkingTunnel) 3_000 else 1_000)
                }
            }
        }
    }

    private fun arrange() {
        val config = activity.resources.configuration
        val wide = config.screenWidthDp >= 700 && config.fontScale < 1.5f
        val content = view<LinearLayout>(R.id.homeContent)
        val gutter = dp(maxOf(if (wide) 30 else 16, (config.screenWidthDp - 960) / 2))
        content.setPaddingRelative(gutter, 0, gutter, dp(22))
        val columns = view<LinearLayout>(R.id.homeColumns)
        if (wide) {
            columns.orientation = LinearLayout.HORIZONTAL
            view<View>(R.id.homeSummary).layoutParams = LinearLayout.LayoutParams(0, -2, 1f)
            view<View>(R.id.accessPanel).layoutParams = LinearLayout.LayoutParams(0, -2, 1.13f)
                .apply { marginStart = dp(20) }
        } else {
            // Keep the screen session and its stop control above device details on phones.
            val details = view<View>(R.id.details)
            view<LinearLayout>(R.id.homeSummary).removeView(details)
            columns.addView(details)
        }
        val link = view<View>(R.id.linkContent)
        val art = view<ImageView>(R.id.linkArt)
        link.addOnLayoutChangeListener { _, l, _, r, _, _, _, _, _ ->
            val w = r - l
            val show = w >= dp(314) && config.fontScale <= 1.1f
            art.isVisible = show
            val end = if (show) dp(116) else dp(19)
            if (link.paddingEnd != end) link.setPaddingRelative(dp(19), dp(19), end, dp(19))
        }
    }

    private fun detail(title: Int): TextView {
        val rows = view<LinearLayout>(R.id.details)
        val cell = activity.layoutInflater.inflate(R.layout.agent_detail, rows, false)
        cell.findViewById<TextView>(R.id.detailLabel).setText(title)
        rows.addView(cell)
        return cell.findViewById(R.id.detailValue)
    }

    private fun row(icon: Int, title: Int, enabled: Boolean = true, action: () -> Unit): TextView {
        val rows = view<LinearLayout>(R.id.accessRows)
        if (rows.childCount > 0) {
            val line = View(activity).apply { setBackgroundColor(Color.rgb(38, 51, 72)) }
            rows.addView(line, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 1).apply {
                marginStart = dp(54)
                marginEnd = dp(16)
            })
        }
        val cell = activity.layoutInflater.inflate(R.layout.agent_access, rows, false)
        cell.findViewById<TextView>(R.id.accessName).setText(title)
        cell.findViewById<ImageView>(R.id.accessIcon).setImageResource(icon)
        cell.findViewById<View>(R.id.accessArrow).isVisible = enabled
        if (enabled) cell.setOnClickListener { action() } else cell.isEnabled = false
        rows.addView(cell)
        return cell.findViewById(R.id.accessState)
    }

    private fun startService() {
        try {
            SphereAgentService.start(activity)
        } catch (_: RuntimeException) {
            lastAttempt = SystemClock.elapsedRealtime() - 8_000L
            unavailable()
        }
    }

    private fun render() {
        val running = SphereAgentService.running
        val connected = socket.isConnected
        if (lastOnline && !connected) lastAttempt = SystemClock.elapsedRealtime()
        lastOnline = connected
        val state = linkHealth(running, connected, SystemClock.elapsedRealtime() - lastAttempt)
        val link = view<TextView>(R.id.linkStatus)
        link.label(when (state) {
            LinkHealth.ONLINE -> R.string.dashboard_connected
            LinkHealth.STARTING -> R.string.dashboard_connecting
            LinkHealth.OFFLINE -> R.string.dashboard_offline
            LinkHealth.STOPPED -> R.string.dashboard_stopped
        }, when (state) {
            LinkHealth.ONLINE -> GOOD
            LinkHealth.STARTING -> Color.WHITE
            else -> WARNING
        })
        if (routeRevision != auth.currentRouteRevision()) {
            val route = auth.serverUrlSnapshot()
            val host = endpointLabel(route.url) ?: activity.getString(R.string.dashboard_unknown)
            view<TextView>(R.id.linkEndpoint).text = host
            routeRevision = route.revision
        }
        view<Button>(R.id.reconnect).apply {
            isVisible = state == LinkHealth.OFFLINE || state == LinkHealth.STOPPED
            if (isVisible) label(if (running) R.string.dashboard_retry else R.string.dashboard_start, Color.WHITE)
        }
        if (running) serviceValue.label(R.string.dashboard_running, GOOD)
        else serviceValue.label(R.string.dashboard_inactive, WARNING)
        if (stream.isActive()) screenRow.label(R.string.dashboard_screen_active, GOOD)
        else if (sharing.isOpen()) screenRow.label(R.string.capture_waiting_row, GOOD)
        else if (RememberedViewing.enabled(activity, auth)) screenRow.label(R.string.capture_available_row, GOOD)
        else if (connected && sharing.viewerRequested()) screenRow.label(R.string.capture_requested, WARNING)
        else screenRow.label(R.string.dashboard_screen_inactive)
        renderTunnel()
    }

    private fun TextView.label(id: Int, tint: Int = MUTED) {
        val value = activity.getString(id)
        if (text.toString() != value) text = value
        if (currentTextColor != tint) setTextColor(tint)
    }

    private fun powerExempt(): Boolean = Build.VERSION.SDK_INT < 23 || runCatching {
        activity.getSystemService(PowerManager::class.java).isIgnoringBatteryOptimizations(activity.packageName)
    }.getOrDefault(false)

    fun refreshPermissions() {
        if (NotificationManagerCompat.from(activity).areNotificationsEnabled()) {
            notificationRow.label(R.string.dashboard_notification_ready, GOOD)
        } else notificationRow.label(R.string.dashboard_notification_detail, WARNING)
        if (Build.VERSION.SDK_INT < 23) powerRow.label(R.string.dashboard_not_applicable)
        else if (powerExempt()) powerRow.label(R.string.dashboard_battery_ready, GOOD)
        else powerRow.label(R.string.dashboard_battery_hint)
        permissionReady = supportsTunnel && runCatching { VpnService.prepare(activity) == null }.getOrDefault(false)
        renderTunnel()
    }

    private fun tunnelState(): TunnelHealth {
        val sample = tunnel.snapshots.value
        return tunnelHealth(sample?.phase, sample?.handshakeEpochSeconds, sample?.sampledAtEpochMs,
            System.currentTimeMillis(), retainedVpnState)
    }

    private fun renderTunnel() {
        when {
            !BuildConfig.APP_SCOPED_VPN_CANARY -> tunnelRow.label(R.string.dashboard_vpn_disabled)
            !supportsTunnel -> tunnelRow.label(R.string.dashboard_vpn_na)
            !permissionReady && consent.isPending(Kind.VPN) -> tunnelRow.label(R.string.dashboard_review, WARNING)
            !permissionReady -> tunnelRow.label(R.string.dashboard_vpn_enable)
            checkingTunnel -> tunnelRow.label(R.string.dashboard_checking)
            else -> when (tunnelState()) {
                TunnelHealth.DISCONNECTED -> tunnelRow.label(R.string.dashboard_vpn_inactive)
                TunnelHealth.NO_CONSENT -> tunnelRow.label(R.string.dashboard_vpn_enable)
                TunnelHealth.PAUSED -> tunnelRow.label(R.string.dashboard_vpn_paused, WARNING)
                TunnelHealth.PENDING -> tunnelRow.label(R.string.dashboard_vpn_wait)
                TunnelHealth.PROTECTED -> tunnelRow.label(R.string.dashboard_vpn_active, GOOD)
                TunnelHealth.UNCONFIRMED -> tunnelRow.label(R.string.dashboard_vpn_unknown, WARNING)
                TunnelHealth.UNKNOWN -> tunnelRow.label(R.string.dashboard_unknown)
            }
        }
    }

    private suspend fun checkTunnel() {
        if (!permissionReady || checkingTunnel) return
        checkingTunnel = true
        renderTunnel()
        try {
            tunnel.request(buildJsonObject {
                put("schema_version", 1)
                put("request_id", UUID.randomUUID().toString())
                put("session_id", UUID.randomUUID().toString())
                put("action", "status")
            })
        } catch (cancelled: CancellationException) {
            throw cancelled
        } catch (_: Exception) {
            // A status read must never apply a profile, reconnect, or re-request permissions.
        } finally {
            checkingTunnel = false
            renderTunnel()
        }
    }

    /** A notification can only navigate to the control, never launch the OS dialog. */
    fun reviewScreenRequest() {
        if (socket.isConnected && !sharing.isOpen() && sharing.viewerRequested() &&
            consent.isPending(Kind.SCREEN)) {
            view<android.widget.ScrollView>(R.id.homeScroll).post {
                if (!activity.isFinishing && !activity.isDestroyed) {
                    view<android.widget.ScrollView>(R.id.homeScroll).smoothScrollTo(0, 0)
                    render()
                }
            }
        }
    }

    private fun enableWebViewing(notifications: () -> Unit) {
        if (ScreenCaptureService.notificationsAvailable(activity)) requestProjection()
        else notificationSettings(notifications, forSharing = true)
    }

    private fun requestProjection() {
        if (sharing.isOpen()) return
        if (!socket.isConnected) {
            Toast.makeText(activity, R.string.dashboard_offline, Toast.LENGTH_SHORT).show()
            return
        }
        consent.clear(Kind.SCREEN)
        open(Intent(activity, ScreenCaptureRequestActivity::class.java))
    }

    private fun manageScreenAccess() {
        MaterialAlertDialogBuilder(activity)
            .setTitle(R.string.capture_title)
            .setMessage(if (RememberedViewing.enabled(activity, auth)) R.string.capture_remember_active else R.string.capture_access_info)
            .setPositiveButton(android.R.string.ok, null)
            .setNegativeButton(R.string.dashboard_capture_stop) { _, _ ->
                sharing.cancelPending()
                if (RememberedViewing.supported()) auth.rememberViewing(false)
                activity.stopService(Intent(activity, ScreenCaptureService::class.java))
                render()
            }.create().showFor(activity)
    }

    fun notificationResult(granted: Boolean) {
        val proceed = shareAfterNotifications
        shareAfterNotifications = false
        refreshPermissions()
        if (!proceed) return
        if (granted && ScreenCaptureService.notificationsAvailable(activity)) {
            requestProjection()
        } else Toast.makeText(activity, R.string.capture_enable_notifications, Toast.LENGTH_LONG).show()
    }

    private fun notificationSettings(request: () -> Unit, forSharing: Boolean) {
        val prefs = activity.getPreferences(Context.MODE_PRIVATE)
        if (Build.VERSION.SDK_INT >= 33 && ContextCompat.checkSelfPermission(
                activity, Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED &&
            (!prefs.getBoolean(NOTIFICATION_ASKED, false) ||
                activity.shouldShowRequestPermissionRationale(Manifest.permission.POST_NOTIFICATIONS))
        ) {
            prefs.edit().putBoolean(NOTIFICATION_ASKED, true).apply()
            shareAfterNotifications = forSharing
            try { exit.external { request() } }
            catch (_: RuntimeException) { shareAfterNotifications = false; unavailable() }
            return
        }
        if (forSharing) Toast.makeText(activity, R.string.capture_enable_notifications, Toast.LENGTH_LONG).show()
        if (Build.VERSION.SDK_INT < 26) return appSettings()
        val settings = if (forSharing && NotificationManagerCompat.from(activity).areNotificationsEnabled()) {
            Intent(Settings.ACTION_CHANNEL_NOTIFICATION_SETTINGS)
                .putExtra(Settings.EXTRA_CHANNEL_ID, ScreenCaptureService.CHANNEL_ID)
        } else Intent(Settings.ACTION_APP_NOTIFICATION_SETTINGS)
        open(settings.putExtra(Settings.EXTRA_APP_PACKAGE, activity.packageName))
    }

    private fun confirmRootCheck() {
        if (rootChecking) return
        MaterialAlertDialogBuilder(activity)
            .setTitle(R.string.dashboard_root)
            .setMessage(R.string.dashboard_root_info)
            .setNegativeButton(android.R.string.cancel, null)
            .setPositiveButton(R.string.dashboard_check) { _, _ ->
                rootChecking = true
                rootRow.label(R.string.dashboard_checking)
                activity.lifecycleScope.launch {
                    try {
                        val ok = withContext(Dispatchers.IO) { RootCheck.check() }
                        if (ok) rootRow.label(R.string.dashboard_root_verified, GOOD)
                        else rootRow.label(R.string.dashboard_root_not_verified, WARNING)
                    } finally {
                        rootChecking = false
                    }
                }
            }.create().showFor(activity)
    }

    private fun appSettings() = open(Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, packageUri))

    private fun open(intent: Intent) {
        try { exit.external { activity.startActivity(intent) } }
        catch (_: RuntimeException) { unavailable() }
    }

    private fun unavailable() {
        Toast.makeText(activity, R.string.dashboard_unavailable, Toast.LENGTH_SHORT).show()
    }

    private companion object {
        const val NOTIFICATION_ASKED = "notifications_asked"
        val GOOD = Color.rgb(118, 235, 196)
        val WARNING = Color.rgb(255, 207, 135)
        val MUTED = Color.rgb(165, 182, 206)
    }
}
