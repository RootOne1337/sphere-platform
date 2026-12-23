package com.sphereplatform.agent.streaming

import android.app.Application
import android.app.AppOpsManager
import android.content.Context
import android.os.Process
import com.sphereplatform.agent.service.ConsentRequests
import com.sphereplatform.agent.store.AuthTokenStore
import io.mockk.every
import io.mockk.mockk
import io.mockk.verify
import org.junit.Assert.*
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [28], manifest = Config.NONE, application = Application::class)
class RememberedViewingTest {
    @Test fun unavailableOnAndroidTenAndLater() {
        assertEquals((24..28).toList(), (21..37).filter { RememberedViewing.supported(it) })
    }

    @Suppress("DEPRECATION")
    @Test fun rememberedSystemChoiceAloneCannotLaunchAnything() {
        val ctx = mockk<Context>(relaxed = true)
        val ops = mockk<AppOpsManager>()
        val auth = mockk<AuthTokenStore>()
        val uid = Process.myUid()
        val name = "org.example.viewer"
        every { ctx.packageName } returns name
        every { ctx.getSystemService(Context.APP_OPS_SERVICE) } returns ops
        every { ops.checkOpNoThrow("android:project_media", uid, name) } returns AppOpsManager.MODE_ALLOWED
        every { auth.permitsRememberedViewing() } returns false
        val session = ScreenShareSession()
        session.viewer(true)
        assertFalse(RememberedViewing.request(ctx, auth, session, mockk<ConsentRequests>()))
        verify(exactly = 0) { ctx.startActivity(any()) }
        every { auth.permitsRememberedViewing() } returns true
        assertTrue("Legacy SDK", RememberedViewing.supported())
        assertTrue("Opt-in", auth.permitsRememberedViewing())
        assertTrue("Existing OS approval", RememberedViewing.systemAllows(ctx))
        verify(exactly = 1) { ops.checkOpNoThrow("android:project_media", uid, name) }
        assertTrue(RememberedViewing.enabled(ctx, auth))
        every { ops.checkOpNoThrow(any<String>(), any(), any()) } returns AppOpsManager.MODE_IGNORED
        assertFalse(RememberedViewing.enabled(ctx, auth))
        every { ops.checkOpNoThrow(any<String>(), any(), any()) } throws SecurityException()
        assertFalse(RememberedViewing.enabled(ctx, auth))
    }
}
