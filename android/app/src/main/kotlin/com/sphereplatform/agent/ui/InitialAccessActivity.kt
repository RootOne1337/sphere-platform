package com.sphereplatform.agent.ui

import android.Manifest
import android.app.Activity
import android.content.Intent
import android.content.pm.PackageManager
import android.net.VpnService
import android.os.Build
import android.os.Bundle
import android.view.View
import android.widget.ImageView
import android.widget.TextView
import android.widget.Toast
import androidx.activity.result.contract.ActivityResultContracts
import androidx.activity.viewModels
import androidx.appcompat.app.AppCompatActivity
import androidx.core.content.ContextCompat
import androidx.core.view.ViewCompat
import androidx.core.view.WindowInsetsCompat
import androidx.core.view.isVisible
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.MutableLiveData
import androidx.lifecycle.ViewModel
import androidx.lifecycle.lifecycleScope
import androidx.lifecycle.viewModelScope
import com.sphereplatform.agent.BuildConfig
import com.sphereplatform.agent.R
import com.sphereplatform.agent.root.RootCheck
import com.sphereplatform.agent.service.ConsentRequests
import com.sphereplatform.agent.store.AuthTokenStore
import com.sphereplatform.agent.streaming.ScreenCaptureRequestActivity
import com.sphereplatform.agent.streaming.RememberedViewing
import com.sphereplatform.agent.streaming.ScreenCaptureService
import com.sphereplatform.agent.streaming.ScreenShareSession
import com.sphereplatform.agent.ui.InitialAccessPlan.Step
import com.sphereplatform.agent.ws.SphereWebSocketClient
import dagger.hilt.android.AndroidEntryPoint
import javax.inject.Inject
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

/** Retains progress through rotation. Nothing here survives process death or holds a grant. */
internal class InitialAccessState : ViewModel() {
    val plan = InitialAccessPlan()
    var started = false
    var checking = false
        private set
    val rootResult = MutableLiveData<Boolean>()
    var awaitingService = false
    var offeredNotifications = false
    var offeredVpn = false

    /** Only the explicit local control button can start the existing read-only check. */
    fun checkControl() {
        if (checking || plan.pending != Step.CONTROL) return
        checking = true
        viewModelScope.launch {
            rootResult.value = withContext(Dispatchers.IO) { RootCheck.check() }
        }
    }
}

/** Internal activity entered once by a newly registered launcher, never by boot or WebSocket. */
@AndroidEntryPoint
class InitialAccessActivity : AppCompatActivity() {
    @Inject lateinit var socket: SphereWebSocketClient
    @Inject lateinit var sharing: ScreenShareSession
    @Inject lateinit var consent: ConsentRequests
    @Inject lateinit var auth: AuthTokenStore

    private val flow by viewModels<InitialAccessState>()
    private lateinit var panel: View
    private var serviceWaitStarted = false
    private val notification = registerForActivityResult(ActivityResultContracts.RequestPermission()) {
        resolved(Step.NOTIFICATIONS)
    }
    private val vpn = registerForActivityResult(ActivityResultContracts.StartActivityForResult()) {
        resolved(Step.VPN)
    }
    private val projection = registerForActivityResult(ActivityResultContracts.StartActivityForResult()) {
        if (flow.plan.pending != Step.SCREEN) return@registerForActivityResult
        if (it.resultCode == Activity.RESULT_OK) {
            flow.awaitingService = true
            awaitProjection()
        } else resolved(Step.SCREEN)
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        if ((savedInstanceState != null && !flow.started) || !socket.isConnected) {
            finish()
            return
        }
        flow.started = true
        setContentView(R.layout.initial_access)
        panel = findViewById(R.id.initialPanel)
        // Up to 440 dp of content plus 20 dp of padding on each side.
        val maxWidth = (480 * resources.displayMetrics.density).toInt()
        if (resources.displayMetrics.widthPixels > maxWidth) {
            panel.layoutParams = panel.layoutParams.apply { width = maxWidth }
        }
        if (Build.VERSION.SDK_INT >= 35) {
            val scroll = findViewById<View>(R.id.initialScroll)
            scroll.fitsSystemWindows = false
            ViewCompat.setOnApplyWindowInsetsListener(scroll) { root, insets ->
                val bars = insets.getInsets(WindowInsetsCompat.Type.systemBars() or WindowInsetsCompat.Type.displayCutout())
                root.setPadding(bars.left, bars.top, bars.right, bars.bottom)
                insets
            }
            ViewCompat.requestApplyInsets(scroll)
        }
        findViewById<TextView>(R.id.initialHost).text = endpointLabel(auth.serverUrlSnapshot().url)
        findViewById<View>(R.id.initialControl).setOnClickListener {
            if (!socket.isConnected || sharing.isOpen()) { finish(); return@setOnClickListener }
            flow.checkControl()
            showStep(Step.CONTROL)
        }
        findViewById<View>(R.id.initialSkip).setOnClickListener {
            if (!flow.checking) resolved(Step.CONTROL)
        }
        flow.rootResult.observe(this) { verified ->
            if (flow.plan.pending == Step.CONTROL) {
                if (!verified) Toast.makeText(this, R.string.initial_control_failed, Toast.LENGTH_SHORT).show()
                resolved(Step.CONTROL)
            }
        }
        showStep(flow.plan.pending ?: Step.NOTIFICATIONS)
        if (flow.awaitingService) awaitProjection()
    }

    override fun onPostResume() {
        super.onPostResume()
        schedule()
    }

    override fun onWindowFocusChanged(hasFocus: Boolean) {
        super.onWindowFocusChanged(hasFocus)
        if (hasFocus) schedule()
    }

    private fun resolved(step: Step) {
        if (flow.plan.resolved(step)) schedule()
    }

    private fun schedule() {
        if (!::panel.isInitialized || isFinishing || isDestroyed) return
        panel.post {
            if (!isFinishing && !isDestroyed && hasWindowFocus() &&
                lifecycle.currentState.isAtLeast(Lifecycle.State.RESUMED) &&
                flow.plan.pending == null && !flow.awaitingService) advance()
        }
    }

    private fun advance() {
        if (!socket.isConnected || sharing.isOpen()) { finish(); return }
        val askNotifications = !flow.offeredNotifications && Build.VERSION.SDK_INT >= 33 && ContextCompat.checkSelfPermission(
            this, Manifest.permission.POST_NOTIFICATIONS,
        ) != PackageManager.PERMISSION_GRANTED
        val vpnIntent = if (!askNotifications && !flow.offeredVpn &&
            Build.VERSION.SDK_INT >= 23 && BuildConfig.APP_SCOPED_VPN_CANARY
        ) {
            flow.offeredVpn = true
            runCatching { VpnService.prepare(this) }.getOrNull()
        } else null
        val step = flow.plan.next(askNotifications, vpnIntent != null,
            ScreenCaptureService.notificationsAvailable(this), socket.isConnected) ?: return
        showStep(step)
        try {
            when (step) {
                Step.NOTIFICATIONS -> if (Build.VERSION.SDK_INT >= 33) {
                    flow.offeredNotifications = true
                    notification.launch(Manifest.permission.POST_NOTIFICATIONS)
                } else resolved(step)
                Step.VPN -> {
                    consent.clear(ConsentRequests.Kind.VPN)
                    vpn.launch(checkNotNull(vpnIntent))
                }
                Step.CONTROL -> Unit
                Step.SCREEN -> {
                    consent.clear(ConsentRequests.Kind.SCREEN)
                    projection.launch(Intent(this, ScreenCaptureRequestActivity::class.java))
                }
                Step.COMPLETE -> {
                    Toast.makeText(this, R.string.initial_retry, Toast.LENGTH_LONG).show()
                    finish()
                }
            }
        } catch (_: RuntimeException) {
            Toast.makeText(this, R.string.dashboard_unavailable, Toast.LENGTH_SHORT).show()
            resolved(step)
        }
    }

    private fun awaitProjection() {
        if (serviceWaitStarted || isFinishing || isDestroyed) return
        serviceWaitStarted = true
        lifecycleScope.launch {
            repeat(40) {
                if (sharing.isOpen() || RememberedViewing.enabled(this@InitialAccessActivity, auth)) {
                    setResult(Activity.RESULT_OK)
                    finish()
                    return@launch
                }
                delay(100)
            }
            flow.awaitingService = false
            resolved(Step.SCREEN)
        }
    }

    private fun showStep(step: Step) {
        val choice = step == Step.CONTROL && !flow.checking
        val (icon, title, body) = when (step) {
            Step.NOTIFICATIONS -> Triple(R.drawable.home_bell, R.string.initial_notifications, R.string.initial_notifications_body)
            Step.VPN -> Triple(R.drawable.home_shield, R.string.initial_vpn, R.string.initial_vpn_body)
            Step.CONTROL -> Triple(R.drawable.home_root, R.string.initial_control,
                if (choice) R.string.initial_control_body else R.string.initial_control_wait)
            else -> Triple(R.drawable.home_screen, R.string.initial_screen, R.string.initial_screen_body)
        }
        findViewById<ImageView>(R.id.initialIcon).setImageResource(icon)
        findViewById<TextView>(R.id.initialTitle).setText(title)
        findViewById<TextView>(R.id.initialBody).setText(body)
        findViewById<View>(R.id.initialControl).isVisible = choice
        findViewById<View>(R.id.initialSkip).isVisible = choice
        findViewById<View>(R.id.initialBusy).isVisible = !choice
        findViewById<TextView>(R.id.initialHint).apply {
            isVisible = step == Step.CONTROL
            setText(if (ScreenCaptureService.notificationsAvailable(this@InitialAccessActivity))
                R.string.initial_hint else R.string.initial_no_screen)
        }
    }
}
