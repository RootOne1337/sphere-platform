package com.sphereplatform.agent.streaming

import android.app.Activity
import android.content.Intent
import android.media.projection.MediaProjectionManager
import android.os.Bundle
import android.widget.Toast
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AppCompatActivity
import androidx.core.content.ContextCompat
import com.google.android.material.dialog.MaterialAlertDialogBuilder
import com.sphereplatform.agent.R
import com.sphereplatform.agent.service.ConsentRequests
import com.sphereplatform.agent.store.AuthTokenStore
import com.sphereplatform.agent.ws.SphereWebSocketClient
import dagger.hilt.android.AndroidEntryPoint
import javax.inject.Inject

/** Each session uses a fresh result from the standard Android permission activity. */
@AndroidEntryPoint
class ScreenCaptureRequestActivity : AppCompatActivity() {
    @Inject lateinit var auth: AuthTokenStore
    @Inject lateinit var session: ScreenShareSession
    @Inject lateinit var consent: ConsentRequests
    @Inject lateinit var socket: SphereWebSocketClient
    private var launched = false
    private var optIn = false
    private var reviewId: Long? = null
    private val viewerId get() = intent.getLongExtra(RememberedViewing.VIEWER, -1L).takeIf { it >= 0 }

    private val request = registerForActivityResult(
        ActivityResultContracts.StartActivityForResult()
    ) { result ->
        val data = result.data
        val ticket = viewerId ?: reviewId
        when {
            !socket.isConnected || session.isOpen() || (ticket != null && !session.awaiting(ticket)) -> finish()
            result.resultCode != Activity.RESULT_OK || data == null -> denied()
            viewerId != null && !RememberedViewing.available(this, auth) -> denied()
            else -> approved(result.resultCode, data)
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        launched = savedInstanceState?.getBoolean("launched") ?: false
        optIn = savedInstanceState?.getBoolean("opt_in") ?: false
        reviewId = savedInstanceState?.getLong("review", -1L)?.takeIf { it >= 0 }
        if (!socket.isConnected || session.isOpen() || !ScreenCaptureService.notificationsAvailable(this)) {
            finish()
            return
        }
        val id = viewerId
        if (id != null) {
            if (!session.awaiting(id) || !RememberedViewing.available(this, auth)) {
                finish()
                return
            }
        } else if (intent.action == RememberedViewing.REVIEW) {
            if (reviewId == null && consent.isPending(ConsentRequests.Kind.SCREEN)) {
                reviewId = session.reserveRequest()
            }
            if (reviewId?.let(session::awaiting) != true) {
                finish()
                return
            }
        }
        if (launched) return
        if (id != null || !RememberedViewing.supported()) {
            askAndroid()
            return
        }
        // Only a local dashboard, onboarding or notification tap can enable this.
        MaterialAlertDialogBuilder(this)
            .setTitle(R.string.capture_remember_title)
            .setMessage(R.string.capture_remember_body)
            .setPositiveButton(R.string.capture_remember_yes) { _, _ ->
                optIn = true
                askAndroid()
            }
            .setNegativeButton(R.string.capture_remember_once) { _, _ -> askAndroid() }
            .setOnCancelListener { denied() }
            .show()
    }

    override fun onSaveInstanceState(outState: Bundle) {
        outState.putBoolean("launched", launched)
        outState.putBoolean("opt_in", optIn)
        outState.putLong("review", reviewId ?: -1L)
        super.onSaveInstanceState(outState)
    }

    private fun askAndroid() {
        if (launched) return
        launched = true
        try {
            val manager = getSystemService(MEDIA_PROJECTION_SERVICE) as MediaProjectionManager
            request.launch(manager.createScreenCaptureIntent())
        } catch (_: RuntimeException) {
            denied()
        }
    }

    private fun approved(code: Int, data: Intent) {
        try {
            val remembered = when {
                viewerId != null -> true
                !RememberedViewing.supported() -> false
                optIn && RememberedViewing.systemAllows(this) -> auth.rememberViewing(true)
                else -> {
                    auth.rememberViewing(false)
                    false
                }
            }
            if (optIn && !remembered) {
                Toast.makeText(this, R.string.capture_once_only, Toast.LENGTH_LONG).show()
            }
            if (remembered && !session.viewerRequested()) {
                // No viewer. Discard this result without starting projection or a codec.
                consent.clear(ConsentRequests.Kind.SCREEN)
            } else {
                val service = Intent(this, ScreenCaptureService::class.java).apply {
                    action = ScreenCaptureService.ACTION_START
                    putExtra(ScreenCaptureService.EXTRA_RESULT_CODE, code)
                    putExtra(ScreenCaptureService.EXTRA_RESULT_DATA, data)
                    putExtra(RememberedViewing.REMEMBERED, remembered)
                    (viewerId ?: reviewId)?.let { putExtra(RememberedViewing.VIEWER, it) }
                }
                ContextCompat.startForegroundService(this, service)
            }
            setResult(Activity.RESULT_OK)
            finish()
        } catch (_: RuntimeException) {
            denied()
        }
    }

    private fun denied() {
        (viewerId ?: reviewId)?.let { session.cancelRequest(it) }
        if (RememberedViewing.supported()) runCatching { auth.rememberViewing(false) }
        consent.clear(ConsentRequests.Kind.SCREEN)
        Toast.makeText(this, R.string.capture_denied, Toast.LENGTH_SHORT).show()
        sendBroadcast(Intent("sphere.SCREEN_CAPTURE_DENIED").setPackage(packageName))
        finish()
    }
}
