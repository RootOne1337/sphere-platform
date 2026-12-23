package com.sphereplatform.agent.streaming

import android.app.AppOpsManager
import android.app.KeyguardManager
import android.content.Context
import android.content.Intent
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.os.Process
import com.sphereplatform.agent.service.ConsentRequests
import com.sphereplatform.agent.store.AuthTokenStore

/**
 * Android 7–9 may remember the owner's choice in the System UI projection dialog.
 * A local opt-in and a fresh system approval are both required. This only reads
 * our own operation. It never writes app-ops, uses root or saves a grant result.
 */
internal object RememberedViewing {
    const val VIEWER = "sphere.viewer_request"
    const val REVIEW = "sphere.local_review"
    const val REMEMBERED = "sphere.remembered"
    private const val REQUEST_LIMIT_MS = 15_000L

    fun supported(sdk: Int = Build.VERSION.SDK_INT) = sdk in 24..28

    @Suppress("DEPRECATION")
    fun systemAllows(context: Context): Boolean {
        if (!supported()) return false
        return runCatching {
            val ops = context.getSystemService(Context.APP_OPS_SERVICE) as AppOpsManager
            ops.checkOpNoThrow("android:project_media", Process.myUid(), context.packageName) ==
                AppOpsManager.MODE_ALLOWED
        }.getOrDefault(false)
    }

    fun enabled(context: Context, auth: AuthTokenStore): Boolean = supported() && runCatching {
        auth.permitsRememberedViewing() && systemAllows(context)
    }.getOrDefault(false)

    fun available(context: Context, auth: AuthTokenStore): Boolean = enabled(context, auth) && runCatching {
        val lock = context.getSystemService(Context.KEYGUARD_SERVICE) as KeyguardManager
        lock.isKeyguardLocked.not() && ScreenCaptureService.notificationsAvailable(context)
    }.getOrDefault(false)

    /** No launches on boot. A real, authenticated viewer must still be waiting. */
    fun request(
        context: Context,
        auth: AuthTokenStore,
        session: ScreenShareSession,
        notice: ConsentRequests,
    ): Boolean {
        if (!available(context, auth)) return false
        val id = session.reserveRequest() ?: return true
        try {
            val review = Intent(context, ScreenCaptureRequestActivity::class.java)
                .putExtra(VIEWER, id)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
            if (!session.awaiting(id)) return true
            context.startActivity(review)
            Handler(Looper.getMainLooper()).postDelayed({
                if (session.cancelRequest(id)) notice.request(ConsentRequests.Kind.SCREEN)
            }, REQUEST_LIMIT_MS)
            return true
        } catch (_: RuntimeException) {
            return !session.cancelRequest(id)
        }
    }
}
