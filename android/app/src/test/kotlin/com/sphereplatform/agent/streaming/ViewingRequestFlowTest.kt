package com.sphereplatform.agent.streaming

import android.app.Application
import android.app.AppOpsManager
import android.app.KeyguardManager
import android.app.NotificationManager
import android.content.Context
import android.content.ContextWrapper
import android.content.Intent
import android.os.Looper
import android.os.Process
import com.sphereplatform.agent.service.ConsentRequests
import com.sphereplatform.agent.store.AuthTokenStore
import io.mockk.every
import io.mockk.mockk
import io.mockk.verify
import java.util.concurrent.TimeUnit
import org.junit.Assert.*
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import org.robolectric.annotation.LooperMode

/** No device permissions or live Activity. Record requests at the Context boundary. */
@Suppress("DEPRECATION")
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [28], manifest = Config.NONE, application = Application::class)
@LooperMode(LooperMode.Mode.PAUSED)
class ViewingRequestFlowTest {
    private val session = ScreenShareSession()
    private val notice = mockk<ConsentRequests>(relaxed = true)
    private val auth = mockk<AuthTokenStore>()
    private val app by lazy { RuntimeEnvironment.getApplication() }
    private val ops = mockk<AppOpsManager>()
    private val requests = mutableListOf<Intent>()
    private var blocked = false

    private val context by lazy {
        object : ContextWrapper(app) {
            override fun getSystemService(name: String): Any? =
                if (name == Context.APP_OPS_SERVICE) ops else super.getSystemService(name)

            override fun startActivity(intent: Intent) {
                if (blocked) throw SecurityException("launch denied by OS")
                requests += intent
            }
        }
    }

    private fun localChoice() {
        val uid = Process.myUid()
        val name = context.packageName
        every { auth.permitsRememberedViewing() } returns true
        every { ops.checkOpNoThrow("android:project_media", uid, name) } returns AppOpsManager.MODE_ALLOWED
    }

    private fun request() = RememberedViewing.request(context, auth, session, notice)
    private fun tick() = shadowOf(Looper.getMainLooper()).idleFor(16, TimeUnit.SECONDS)

    @Test fun noLaunchAtBootAndOnlyOneReviewForRepeatedDemand() {
        localChoice()
        request()
        assertTrue(requests.isEmpty())
        repeat(30) {
            session.viewer(true)
            assertTrue(request())
        }
        val intent = requests.single()
        assertEquals(ScreenCaptureRequestActivity::class.java.name, intent.component?.className)
        assertEquals(setOf(RememberedViewing.VIEWER), intent.extras?.keySet())
        val id = intent.getLongExtra(RememberedViewing.VIEWER, -1L)
        assertTrue(session.awaiting(id))
        session.viewer(false)
        tick()
        assertFalse(session.awaiting(id))
        assertFalse(session.isOpen())
        verify(exactly = 0) { notice.request(any()) }
    }

    @Test fun unansweredReviewIsRetiredAndNotifiedOnce() {
        localChoice()
        session.viewer(true)
        assertTrue(request())
        val ticket = requests.single().getLongExtra(RememberedViewing.VIEWER, -1L)
        tick()
        tick()
        assertFalse(session.awaiting(ticket))
        assertFalse(session.attach(Any(), ticket) {})
        verify(exactly = 1) { notice.request(ConsentRequests.Kind.SCREEN) }
    }

    @Test fun lockOrMissingNotificationPreventsLaunch() {
        localChoice()
        session.viewer(true)
        val lock = shadowOf(app.getSystemService(KeyguardManager::class.java))
        lock.setKeyguardLocked(true)
        assertFalse(request())
        lock.setKeyguardLocked(false)
        shadowOf(app.getSystemService(NotificationManager::class.java)).setNotificationsEnabled(false)
        assertFalse(request())
        assertTrue(requests.isEmpty())
        assertFalse(session.isOpen())
    }

    @Test fun launchFailureReleasesTheTicketForVisibleReview() {
        localChoice()
        blocked = true
        session.viewer(true)
        assertFalse(request())
        assertNotNull(session.reserveRequest())
        assertFalse(session.isOpen())
    }

    @Config(sdk = [34])
    @Test fun android14NeverUsesTheLegacyBranchEvenForAnOldChoice() {
        session.viewer(true)
        assertFalse(request())
        assertTrue(requests.isEmpty())
        assertFalse(session.isOpen())
        verify(exactly = 0) { auth.permitsRememberedViewing() }
        verify(exactly = 0) { ops.checkOpNoThrow(any<String>(), any(), any()) }
    }
}
