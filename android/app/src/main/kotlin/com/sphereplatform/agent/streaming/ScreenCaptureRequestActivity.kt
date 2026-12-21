package com.sphereplatform.agent.streaming

import android.app.Activity
import android.content.Intent
import android.media.projection.MediaProjectionManager
import android.os.Bundle
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AppCompatActivity
import androidx.core.content.ContextCompat

/**
 * Transparent, UI-less Activity whose sole purpose is to trigger the system
 * MediaProjection permission dialog and forward the result to
 * [ScreenCaptureService].
 *
 * Declared with Theme.Translucent.NoTitleBar so it is invisible to the user.
 */
class ScreenCaptureRequestActivity : AppCompatActivity() {

    private val projectionLauncher = registerForActivityResult(
        ActivityResultContracts.StartActivityForResult()
    ) { result ->
        if (result.resultCode == Activity.RESULT_OK && result.data != null) {
            try {
                ContextCompat.startForegroundService(this,
                Intent(this, ScreenCaptureService::class.java).apply {
                    action = ScreenCaptureService.ACTION_START
                    putExtra(ScreenCaptureService.EXTRA_RESULT_CODE, result.resultCode)
                    putExtra(ScreenCaptureService.EXTRA_RESULT_DATA, result.data)
                }
                )
            } catch (_: RuntimeException) { denied() }
        } else denied()
        finish()
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        if (savedInstanceState == null) {
            try {
                val mpManager = getSystemService(MEDIA_PROJECTION_SERVICE) as MediaProjectionManager
                projectionLauncher.launch(mpManager.createScreenCaptureIntent())
            } catch (_: RuntimeException) {
                denied()
                finish()
            }
        }
    }

    private fun denied() {
        sendBroadcast(Intent("sphere.SCREEN_CAPTURE_DENIED").setPackage(packageName))
    }
}
