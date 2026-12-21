package com.sphereplatform.agent.streaming

import android.app.Activity
import android.content.Intent
import android.media.projection.MediaProjectionManager
import android.os.Bundle
import android.widget.Toast
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AppCompatActivity
import androidx.core.content.ContextCompat
import com.sphereplatform.agent.R

/** Only opened by a local choice. Android owns the projection prompt and the result. */
class ScreenCaptureRequestActivity : AppCompatActivity() {
    private val request = registerForActivityResult(
        ActivityResultContracts.StartActivityForResult()
    ) { result ->
        if (result.resultCode == Activity.RESULT_OK && result.data != null) {
            val service = Intent(this, ScreenCaptureService::class.java).apply {
                action = ScreenCaptureService.ACTION_START
                putExtra(ScreenCaptureService.EXTRA_RESULT_CODE, result.resultCode)
                putExtra(ScreenCaptureService.EXTRA_RESULT_DATA, result.data)
                putExtra(ScreenCaptureService.EXTRA_CONTINUOUS, intent.getBooleanExtra(
                    ScreenCaptureService.EXTRA_CONTINUOUS, false))
                putExtra(ScreenCaptureService.EXTRA_REQUEST, intent.getLongExtra(ScreenCaptureService.EXTRA_REQUEST, -1L))
            }
            try { ContextCompat.startForegroundService(this, service) }
            catch (_: RuntimeException) { denied() }
        } else denied()
        finish()
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        if (savedInstanceState != null) return
        try {
            val manager = getSystemService(MEDIA_PROJECTION_SERVICE) as MediaProjectionManager
            request.launch(manager.createScreenCaptureIntent())
        } catch (_: RuntimeException) {
            denied()
            finish()
        }
    }

    private fun denied() {
        Toast.makeText(this, R.string.capture_denied, Toast.LENGTH_SHORT).show()
        sendBroadcast(Intent("sphere.SCREEN_CAPTURE_DENIED").setPackage(packageName))
    }
}
