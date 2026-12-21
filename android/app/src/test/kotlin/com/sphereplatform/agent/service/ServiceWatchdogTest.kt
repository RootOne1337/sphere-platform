package com.sphereplatform.agent.service

import android.app.AlarmManager
import android.app.Application
import android.content.Context
import io.mockk.every
import io.mockk.mockk
import io.mockk.verify
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [28], manifest = Config.NONE, application = Application::class)
class ServiceWatchdogTest {
    @Test fun anUnavailableAlarmServiceCannotAbortApplicationOrDashboardStartup() {
        val context = mockk<Context>()
        every { context.getSystemService(AlarmManager::class.java) } throws SecurityException()
        ServiceWatchdog.schedule(context)
        verify(exactly = 1) { context.getSystemService(AlarmManager::class.java) }
    }
}
