package com.sphereplatform.agent

import android.app.Application
import android.content.Context
import android.content.Intent
import com.sphereplatform.agent.service.ServiceWatchdog
import com.sphereplatform.agent.service.SphereAgentService
import com.sphereplatform.agent.vpn.AppVpnAutoStart
import com.sphereplatform.agent.workers.AutoEnrollmentWorker
import com.sphereplatform.agent.workers.KeepAliveWorker
import io.mockk.*
import org.junit.After
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [28], manifest = Config.NONE, application = Application::class)
class BootReceiverTest {
    private val context = mockk<Context>(relaxed = true)
    private val receiver = BootReceiver()
    private val components = arrayOf(
        ServiceWatchdog.Companion, SphereAgentService.Companion, AutoEnrollmentWorker.Companion,
        KeepAliveWorker.Companion, AppVpnAutoStart,
    )

    @Before fun init() {
        mockkObject(components.first(), *components.drop(1).toTypedArray())
        every { ServiceWatchdog.isEnrolled(context) } returns true
        every { ServiceWatchdog.schedule(context) } just Runs
        every { KeepAliveWorker.schedule(context) } just Runs
        every { AutoEnrollmentWorker.schedule(context) } just Runs
        every { AppVpnAutoStart.start(context) } just Runs
        every { SphereAgentService.start(context) } just Runs
    }

    @After fun cleanup() {
        try {
            verify(exactly = 0) {
                context.startActivity(any())
                context.startActivity(any(), any())
                context.startActivities(any())
            }
        } finally {
            unmockkObject(components.first(), *components.drop(1).toTypedArray())
        }
    }

    @Test fun bootUpgradeAndUnlockRecoverInBackground() {
        val actions = listOf(Intent.ACTION_BOOT_COMPLETED, Intent.ACTION_MY_PACKAGE_REPLACED,
            "android.intent.action.QUICKBOOT_POWERON", Intent.ACTION_USER_PRESENT)
        actions.forEach { receiver.onReceive(context, Intent(it)) }
        verify(exactly = actions.size) {
            SphereAgentService.start(context)
            ServiceWatchdog.schedule(context)
            KeepAliveWorker.schedule(context)
        }
        verify(exactly = 0) { AutoEnrollmentWorker.schedule(context) }
    }

    @Test fun anUnconfiguredInstanceDoesNotStartAnIdleService() {
        every { ServiceWatchdog.isEnrolled(context) } returns false
        receiver.onReceive(context, Intent(Intent.ACTION_BOOT_COMPLETED))
        verify(exactly = 1) { AutoEnrollmentWorker.schedule(context) }
        verify(exactly = 0) {
            ServiceWatchdog.schedule(context)
            SphereAgentService.start(context)
        }
    }

    @Test fun optionalRecoveryFailuresCannotPreventAgentStartup() {
        every { KeepAliveWorker.schedule(context) } throws IllegalStateException()
        every { ServiceWatchdog.schedule(context) } throws SecurityException()
        receiver.onReceive(context, Intent(Intent.ACTION_MY_PACKAGE_REPLACED))
        verify(exactly = 1) { SphereAgentService.start(context) }
    }

    @Test fun deniedForegroundStartLeavesBackgroundRecoveryScheduled() {
        every { SphereAgentService.start(context) } throws IllegalStateException()
        receiver.onReceive(context, Intent(Intent.ACTION_BOOT_COMPLETED))
        verify(exactly = 1) {
            ServiceWatchdog.schedule(context)
            KeepAliveWorker.schedule(context)
        }
    }

    @Test fun unrelatedIntentsAreIgnored() {
        receiver.onReceive(context, Intent(Intent.ACTION_VIEW))
        receiver.onReceive(context, Intent())
        verify(exactly = 0) {
            KeepAliveWorker.schedule(context)
            AppVpnAutoStart.start(context)
            SphereAgentService.start(context)
            AutoEnrollmentWorker.schedule(context)
        }
    }
}
