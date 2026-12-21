package com.sphereplatform.agent.ui

import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.net.ConnectivityManager
import android.net.NetworkCapabilities
import android.os.Build
import android.os.Debug
import android.view.View
import android.widget.LinearLayout
import android.widget.TextView
import android.widget.Toast
import androidx.appcompat.app.AlertDialog
import androidx.appcompat.app.AppCompatActivity
import androidx.lifecycle.DefaultLifecycleObserver
import androidx.lifecycle.LifecycleOwner
import androidx.lifecycle.lifecycleScope
import com.google.android.material.dialog.MaterialAlertDialogBuilder
import com.sphereplatform.agent.BuildConfig
import com.sphereplatform.agent.R
import com.sphereplatform.agent.logging.FileLoggingTree
import com.sphereplatform.agent.service.AgentHealth
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import javax.inject.Inject
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

/** Read process metrics only on demand. No disk scans on the dashboard or at boot. */
class AgentDiagnostics @Inject constructor(
    private val health: AgentHealth,
    private val logs: FileLoggingTree,
) {
    fun show(owner: AppCompatActivity) {
        val content = owner.layoutInflater.inflate(R.layout.agent_diagnostics, null)
        val rows = content.findViewById<LinearLayout>(R.id.healthRows)
        val events = content.findViewById<LinearLayout>(R.id.healthHistory)
        val refresh = content.findViewById<View>(R.id.healthRefresh)
        val version = "Sphere ${BuildConfig.VERSION_NAME} · API ${Build.VERSION.SDK_INT} · ${Build.SUPPORTED_ABIS.firstOrNull().orEmpty()}"
        content.findViewById<TextView>(R.id.healthVersion).text = version
        val dialog = MaterialAlertDialogBuilder(owner)
            .setView(content)
            .setPositiveButton(android.R.string.ok, null)
            .setNeutralButton(R.string.health_copy, null)
            .create()
        var fetch: Job? = null
        dialog.showFor(owner) { fetch?.cancel() }
        val copy = dialog.getButton(AlertDialog.BUTTON_NEUTRAL)
        fun update() {
            if (fetch?.isActive == true) return
            refresh.isEnabled = false
            copy.isEnabled = false
            fetch = owner.lifecycleScope.launch {
                val (pss, size, transport) = withContext(Dispatchers.IO) {
                    Triple(
                        runCatching { Debug.getPss() }.getOrNull()?.takeIf { it > 0 },
                        runCatching { logs.bytesOnDisk() }.getOrNull(),
                        transport(owner.applicationContext),
                    )
                }
                if (!dialog.isShowing || owner.isFinishing || owner.isDestroyed) return@launch
                val snapshot = health.snapshot()
                val unknown = "—"
                val summary = StringBuilder(version).append('\n')
                rows.removeAllViews()
                events.removeAllViews()
                fun row(parent: LinearLayout, label: String, value: String) {
                    val cell = owner.layoutInflater.inflate(R.layout.agent_detail, parent, false)
                    cell.findViewById<TextView>(R.id.detailLabel).text = label
                    cell.findViewById<TextView>(R.id.detailValue).text = value
                    parent.addView(cell)
                    summary.append(label).append("  ").append(value).append('\n')
                }
                fun metric(key: Int, value: String) = row(rows, owner.getString(key), value)
                metric(R.string.health_service_time, duration(snapshot.serviceMs))
                metric(R.string.health_online_time, duration(snapshot.connectedMs))
                metric(R.string.health_ping, snapshot.pingAgeMs?.let { owner.getString(R.string.health_ago_s, it / 1000) } ?: unknown)
                metric(R.string.health_connection_count, snapshot.connections.toString())
                metric(R.string.health_network, owner.getString(transport))
                metric(R.string.health_pss, pss?.let { owner.getString(R.string.health_mib, it / 1024.0) } ?: unknown)
                metric(R.string.health_log_size, size?.let { owner.getString(R.string.health_kib, (it + 1023) / 1024) } ?: unknown)
                metric(R.string.health_missed, logs.getDroppedEntryCount().toString())
                metric(R.string.health_log_loss, logs.writeErrorCount().toString())
                val clock = SimpleDateFormat("HH:mm:ss", Locale.getDefault())
                if (snapshot.entries.isEmpty()) row(events, owner.getString(R.string.health_empty_events), "")
                snapshot.entries.forEach {
                    row(events, owner.getString(eventTitle(it.event)), clock.format(Date(it.timeMs)))
                }
                copy.setOnClickListener {
                    val manager = owner.getSystemService(Context.CLIPBOARD_SERVICE) as? ClipboardManager
                    val ok = manager != null && runCatching {
                        manager.setPrimaryClip(ClipData.newPlainText("Sphere", summary.toString()))
                    }.isSuccess
                    if (!ok || Build.VERSION.SDK_INT < 33) Toast.makeText(owner,
                        if (ok) R.string.health_copied else R.string.dashboard_unavailable, Toast.LENGTH_SHORT).show()
                }
                copy.isEnabled = true
                refresh.isEnabled = true
            }
        }
        refresh.setOnClickListener { update() }
        update()
    }

    private fun eventTitle(event: AgentHealth.Event): Int = when (event) {
        AgentHealth.Event.START -> R.string.health_ev_start
        AgentHealth.Event.AUTHENTICATED -> R.string.health_ev_online
        AgentHealth.Event.LOST -> R.string.health_ev_lost
        AgentHealth.Event.STOP -> R.string.health_ev_stop
        AgentHealth.Event.CAPTURE_READY -> R.string.health_ev_capture_ready
        AgentHealth.Event.CAPTURE_ON -> R.string.health_ev_capture_on
        AgentHealth.Event.CAPTURE_PAUSED -> R.string.health_ev_capture_paused
        AgentHealth.Event.CAPTURE_OFF -> R.string.health_ev_capture_off
        AgentHealth.Event.CAPTURE_FAILED -> R.string.health_ev_capture_fail
    }

    @Suppress("DEPRECATION")
    private fun transport(context: Context): Int = try {
        val cm = context.getSystemService(Context.CONNECTIVITY_SERVICE) as ConnectivityManager
        if (Build.VERSION.SDK_INT >= 23) {
            val current = cm.activeNetwork?.let { cm.getNetworkCapabilities(it) }
            when {
                current == null -> R.string.health_net_none
                current.hasTransport(NetworkCapabilities.TRANSPORT_VPN) -> R.string.health_net_vpn
                current.hasTransport(NetworkCapabilities.TRANSPORT_WIFI) -> R.string.health_net_wifi
                current.hasTransport(NetworkCapabilities.TRANSPORT_ETHERNET) -> R.string.health_net_wired
                current.hasTransport(NetworkCapabilities.TRANSPORT_CELLULAR) -> R.string.health_net_mobile
                else -> R.string.health_net_other
            }
        } else {
            when (cm.activeNetworkInfo?.type) {
                null -> R.string.health_net_none
                ConnectivityManager.TYPE_MOBILE -> R.string.health_net_mobile
                ConnectivityManager.TYPE_WIFI -> R.string.health_net_wifi
                ConnectivityManager.TYPE_ETHERNET -> R.string.health_net_wired
                ConnectivityManager.TYPE_VPN -> R.string.health_net_vpn
                else -> R.string.health_net_other
            }
        }
    } catch (_: RuntimeException) { R.string.dashboard_unknown }
}

/** Release the window on rotation or when Home finishes the dashboard. */
internal fun AlertDialog.showFor(owner: AppCompatActivity, cleanup: () -> Unit = {}) {
    val observer = object : DefaultLifecycleObserver {
        override fun onDestroy(owner: LifecycleOwner) { dismiss() }
    }
    owner.lifecycle.addObserver(observer)
    setOnDismissListener {
        owner.lifecycle.removeObserver(observer)
        cleanup()
    }
    show()
}

internal fun duration(milliseconds: Long?): String {
    val seconds = milliseconds?.coerceAtLeast(0L)?.div(1000L) ?: return "—"
    return String.format(Locale.ROOT, "%02d:%02d:%02d", seconds / 3600, seconds / 60 % 60, seconds % 60)
}
