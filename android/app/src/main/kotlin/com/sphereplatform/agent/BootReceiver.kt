package com.sphereplatform.agent

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import com.sphereplatform.agent.service.ServiceWatchdog
import com.sphereplatform.agent.service.SphereAgentService
import com.sphereplatform.agent.vpn.AppVpnAutoStart
import com.sphereplatform.agent.workers.AutoEnrollmentWorker
import com.sphereplatform.agent.workers.KeepAliveWorker
import timber.log.Timber

/** Recover the management service without taking focus or requesting permissions. */
class BootReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        when (intent.action) {
            Intent.ACTION_BOOT_COMPLETED, QUICK_BOOT, Intent.ACTION_USER_PRESENT,
            Intent.ACTION_MY_PACKAGE_REPLACED -> Unit
            else -> return
        }

        // Secondary schedulers must not block an allowed foreground start.
        attempt("periodic recovery") { KeepAliveWorker.schedule(context) }
        attempt("VPN restore") { AppVpnAutoStart.start(context) }
        if (ServiceWatchdog.isEnrolled(context)) {
            attempt("watchdog") { ServiceWatchdog.schedule(context) }
            attempt("agent") { SphereAgentService.start(context) }
        } else {
            // AutoEnrollmentWorker starts the service after obtaining credentials.
            // Avoid an idle foreground service and alarm per unconfigured instance.
            attempt("enrollment") { AutoEnrollmentWorker.schedule(context) }
        }
    }

    private inline fun attempt(operation: String, run: () -> Unit) {
        try {
            run()
        } catch (e: RuntimeException) {
            // A vendor can defer FGS launches. BootRecoveryJobService also retries.
            Timber.w("BootReceiver %s deferred (%s)", operation, e.javaClass.simpleName)
        }
    }

    private companion object {
        const val QUICK_BOOT = "android.intent.action.QUICKBOOT_POWERON"
    }
}
