package com.sphereplatform.agent.workers

import android.app.Application
import androidx.work.ListenableWorker.Result
import androidx.work.WorkerParameters
import com.sphereplatform.agent.logging.CrashHandler
import com.sphereplatform.agent.logging.FileLoggingTree
import com.sphereplatform.agent.logging.LogcatCollector
import com.sphereplatform.agent.provisioning.InstanceRegistrationGuard
import com.sphereplatform.agent.store.AuthTokenStore
import io.mockk.coEvery
import io.mockk.coVerify
import io.mockk.coVerifyOrder
import io.mockk.every
import io.mockk.mockk
import io.mockk.verify
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.async
import kotlinx.coroutines.test.runTest
import okhttp3.OkHttpClient
import okhttp3.Protocol
import okhttp3.Request
import okhttp3.Response
import okhttp3.ResponseBody.Companion.toResponseBody
import okio.Buffer
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.annotation.Config
import java.io.IOException

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [28], manifest = Config.NONE, application = Application::class)
class LogUploadWorkerTest {
    private val auth = mockk<AuthTokenStore>(relaxed = true)
    private val registrationGuard = mockk<InstanceRegistrationGuard>(relaxed = true)
    private val loggingTree = mockk<FileLoggingTree>(relaxed = true)
    private val logcatCollector = mockk<LogcatCollector>(relaxed = true)
    private val requests = mutableListOf<Request>()
    private var responseCode = 200
    private var retryAfter: String? = null
    private var beforeResponse: ((Request) -> Unit)? = null
    private val client = OkHttpClient.Builder().addInterceptor { chain ->
        requests += chain.request()
        beforeResponse?.invoke(chain.request())
        Response.Builder().request(chain.request()).protocol(Protocol.HTTP_1_1)
            .code(responseCode).message("fixture").body("accepted".toResponseBody())
            .apply { retryAfter?.let { header("Retry-After", it) } }.build()
    }.build()

    private fun worker() = LogUploadWorker(
        RuntimeEnvironment.getApplication(), mockk<WorkerParameters>(relaxed = true),
        auth, registrationGuard, loggingTree, logcatCollector, client,
    )

    @Test fun `copied credentials are not used for log upload before clone rebind succeeds`() = runTest {
        every { auth.getToken() } returns "copied-access-token"
        coEvery { registrationGuard.ensureRegistered() } throws IOException("clone rebind unavailable")

        assertEquals(Result.retry(), worker().doWork())

        coVerify(exactly = 1) { registrationGuard.ensureRegistered() }
        coVerify(exactly = 0) { auth.getFreshTokenForRoute(any(), any()) }
        assertTrue("Log upload must not use the copied device identity", requests.isEmpty())
    }

    @Test fun `log upload occurs only after clone credentials have been rebound`() = runTest {
        every { auth.getToken() } returns "copied-access-token"
        every { auth.getServerUrl() } returns "https://management.test"
        every { auth.connectionRoutesSnapshot() } returns
            AuthTokenStore.ConnectionRoutes(0, listOf("https://management.test"))
        every { auth.getDeviceId() } returns "device-after-rebind"
        coEvery { auth.getFreshTokenForRoute(any(), "https://management.test") } returns "fresh-device-token"
        every { loggingTree.readRecentLogs(any()) } returns "sphere-file-logs"
        every { logcatCollector.collectSphereOnly(lines = 300) } returns "sphere-logcat"

        assertEquals(Result.success(), worker().doWork())

        coVerifyOrder {
            registrationGuard.ensureRegistered()
            auth.getFreshTokenForRoute(any(), "https://management.test")
        }
        val request = requests.single()
        assertEquals("https", request.url.scheme)
        assertEquals("fresh-device-token", request.header("X-API-Key"))
        assertEquals("device-after-rebind", request.header("X-Device-Id"))
    }

    @Test fun `persisted crash record is uploaded and removed only after server accepts it`() = runTest {
        prepareUploadCredentials()
        val crashFile = CrashHandler.crashLogFile(RuntimeEnvironment.getApplication())
        crashFile.writeText("=== CRASH fixture ===\\njava.lang.IllegalStateException: stream failed")

        try {
            assertEquals(Result.success(), worker().doWork())

            val body = Buffer().also { requests.single().body!!.writeTo(it) }.readUtf8()
            assertTrue("crash evidence must reach remote diagnostics", body.contains("stream failed"))
            assertTrue("accepted crash evidence must not be uploaded on every retry", !crashFile.exists())
        } finally {
            crashFile.delete()
        }
    }

    @Test fun `log upload retries the next saved route after a network failure`() = runTest {
        prepareUploadCredentials(
            routes = listOf("https://primary.test", "https://backup.test"),
        )
        beforeResponse = { request ->
            if (request.url.host == "primary.test") throw IOException("primary route unavailable")
        }

        assertEquals(Result.success(), worker().doWork())

        assertEquals(
            listOf("https://primary.test/api/v1/logs/upload", "https://backup.test/api/v1/logs/upload"),
            requests.map { it.url.toString() },
        )
        coVerifyOrder {
            auth.getFreshTokenForRoute(any(), "https://primary.test")
            auth.getFreshTokenForRoute(any(), "https://backup.test")
        }
        requests.forEach { request ->
            assertEquals("fresh-device-token", request.header("X-API-Key"))
            assertEquals("device-1", request.header("X-Device-Id"))
        }
    }

    @Test fun `authentication rejection does not fan credentials out to backup routes`() = runTest {
        prepareUploadCredentials(
            routes = listOf("https://primary.test", "https://backup.test"),
        )
        responseCode = 401

        assertEquals(Result.retry(), worker().doWork())

        assertEquals("Do not send credentials to another route after an auth rejection", 1, requests.size)
        assertEquals("primary.test", requests.single().url.host)
        coVerify(exactly = 0) { auth.getFreshTokenForRoute(any(), "https://backup.test") }
    }

    @Test fun `journal quota refusal suppresses new workers without touching crash or backup`() = runTest {
        prepareUploadCredentials(listOf("https://primary.test", "https://backup.test"))
        responseCode = 507
        retryAfter = "900"
        val crashFile = CrashHandler.crashLogFile(RuntimeEnvironment.getApplication())
        crashFile.writeText("=== CRASH fixture ===\nkeep until accepted")

        try {
            assertEquals(Result.retry(), worker().doWork())
            assertEquals(Result.retry(), worker().doWork())
            assertEquals(Result.retry(), worker().doWork())

            assertEquals("primary.test", requests.single().url.host)
            coVerify(exactly = 1) { auth.getFreshTokenForRoute(any(), "https://primary.test") }
            coVerify(exactly = 0) { auth.getFreshTokenForRoute(any(), "https://backup.test") }
            verify(exactly = 1) { logcatCollector.collectSphereOnly(lines = 300) }
            assertTrue(crashFile.readText().contains("keep until accepted"))

            every { auth.getDeviceId() } returns "device-after-rebind"
            responseCode = 200
            assertEquals(Result.success(), worker().doWork())
            assertEquals("device-after-rebind", requests.last().header("X-Device-Id"))
            assertTrue(!crashFile.exists())
        } finally {
            crashFile.delete()
        }
    }

    @Test fun `overlapping work observes the first quota response before attempting upload`() = runTest {
        prepareUploadCredentials(listOf("https://primary.test", "https://backup.test"))
        responseCode = 507
        retryAfter = "900"
        val firstEnteredRefresh = CompletableDeferred<Unit>()
        val finishRefresh = CompletableDeferred<Unit>()
        coEvery { auth.getFreshTokenForRoute(any(), any()) } coAnswers {
            firstEnteredRefresh.complete(Unit)
            finishRefresh.await()
            "fresh-device-token"
        }

        val first = async { worker().doWork() }
        firstEnteredRefresh.await()
        val second = async { worker().doWork() }
        val third = async { worker().doWork() }
        testScheduler.runCurrent()
        assertTrue(!second.isCompleted && !third.isCompleted)
        assertTrue(requests.isEmpty())

        finishRefresh.complete(Unit)
        assertEquals(Result.retry(), first.await())
        assertEquals(Result.retry(), second.await())
        assertEquals(Result.retry(), third.await())
        assertEquals("primary.test", requests.single().url.host)
        coVerify(exactly = 1) { auth.getFreshTokenForRoute(any(), any()) }
    }

    @Test fun `crash record is retained when server rejects log upload`() = runTest {
        prepareUploadCredentials()
        responseCode = 503
        val crashFile = CrashHandler.crashLogFile(RuntimeEnvironment.getApplication())
        crashFile.writeText("=== CRASH fixture ===\\nretry me")

        try {
            assertEquals(Result.retry(), worker().doWork())

            assertTrue("failed upload must retain the only crash evidence", crashFile.exists())
            assertTrue(crashFile.readText().contains("retry me"))
        } finally {
            crashFile.delete()
        }
    }

    @Test fun `new crash arriving during upload is retained for the next attempt`() = runTest {
        prepareUploadCredentials()
        val crashFile = CrashHandler.crashLogFile(RuntimeEnvironment.getApplication())
        crashFile.writeText("=== CRASH first ===\\noriginal")
        beforeResponse = { crashFile.appendText("\\n=== CRASH later ===\\nnew evidence") }

        try {
            assertEquals(Result.success(), worker().doWork())

            assertTrue("a newer crash must not be deleted with the uploaded snapshot", crashFile.exists())
            assertTrue(crashFile.readText().contains("new evidence"))
        } finally {
            beforeResponse = null
            crashFile.delete()
        }
    }

    @Test fun `large logcat cannot exceed server entry cap or hide crash tail`() = runTest {
        prepareUploadCredentials()
        every { logcatCollector.collectSphereOnly(lines = 300) } returns "x".repeat(600 * 1024)
        every { loggingTree.readRecentWebSocketLifecycleLogs(any()) } returns
            "2026-09-26T16:28:08.033 I/SphereWebSocketClient: ws_lifecycle event=onFailure route_slot=0 phase=authenticated error_type=SocketTimeoutException\n"
        val crashFile = CrashHandler.crashLogFile(RuntimeEnvironment.getApplication())
        crashFile.writeText(
            "OLD_CRASH_MARKER" + "y".repeat(140 * 1024) + "NEW_CRASH_TAIL_MARKER",
        )

        try {
            assertEquals(Result.success(), worker().doWork())

            val body = Buffer().also { requests.single().body!!.writeTo(it) }.readByteArray()
            assertTrue("request must leave headroom under the backend 512 KiB limit", body.size <= 480 * 1024)
            val text = body.toString(Charsets.UTF_8)
            assertTrue("newest crash evidence must survive whole-request truncation", text.contains("NEW_CRASH_TAIL_MARKER"))
            assertTrue("priority WebSocket evidence must survive a saturated logcat upload", text.contains("ws_lifecycle event=onFailure"))
            assertTrue("oldest crash bytes are intentionally outside the bounded tail", !text.contains("OLD_CRASH_MARKER"))
            assertTrue("accepted tail retires the unchanged crash file", !crashFile.exists())
        } finally {
            crashFile.delete()
        }
    }

    @Test fun `priority websocket events are not duplicated when present in the regular tail`() = runTest {
        prepareUploadCredentials()
        val event = "2026-09-26T17:08:19.567 I/SphereWebSocketClient: ws_lifecycle event=onFailure attempt_id=1 route_slot=0 phase=authenticated error_type=SocketTimeoutException"
        every { loggingTree.readRecentLogs(any()) } returns "ordinary log line\n$event\n"
        every { loggingTree.readRecentWebSocketLifecycleLogs(any()) } returns "$event\n"

        assertEquals(Result.success(), worker().doWork())

        val body = Buffer().also { requests.single().body!!.writeTo(it) }.readUtf8()
        assertEquals(
            "upload must contain a lifecycle event once even when both bounded sources return it",
            1,
            body.lineSequence().count { it.contains("ws_lifecycle event=onFailure") },
        )
    }

    @Test fun `queue overflow count reaches authenticated diagnostics even with oversized logcat`() = runTest {
        prepareUploadCredentials()
        every { loggingTree.getDroppedEntryCount() } returns 744L
        every { loggingTree.writeErrorCount() } returns 12L
        every { logcatCollector.collectSphereOnly(lines = 300) } returns "x".repeat(600 * 1024)
        assertEquals(Result.success(), worker().doWork())
        val body = Buffer().also { requests.single().body!!.writeTo(it) }.readByteArray()
        assertTrue(body.size <= 480 * 1024)
        assertTrue(body.toString(Charsets.UTF_8).contains("dropped_entries_total=744 counter_scope=process"))
        assertTrue(body.toString(Charsets.UTF_8).contains("write_errors_total=12 counter_scope=process"))
    }

    @Test fun `old diagnostics are filtered before upload`() = runTest {
        prepareUploadCredentials()
        every { loggingTree.readRecentLogs(any()) } returns "recovered apiKey=sample-value"
        every { logcatCollector.collectSphereOnly(lines = 300) } returns "Authorization: Bearer sample-value"
        assertEquals(Result.success(), worker().doWork())
        val body = Buffer().also { requests.single().body!!.writeTo(it) }.readUtf8()
        assertTrue(body.contains("recovered"))
        assertTrue(!body.contains("sample-value"))
    }

    private fun prepareUploadCredentials(routes: List<String> = listOf("https://management.test")) {
        every { auth.getToken() } returns "access-token"
        every { auth.getServerUrl() } returns "https://management.test"
        every { auth.getDeviceId() } returns "device-1"
        every { auth.connectionRoutesSnapshot() } returns AuthTokenStore.ConnectionRoutes(0, routes)
        coEvery { auth.getFreshTokenForRoute(any(), any()) } returns "fresh-device-token"
        every { loggingTree.readRecentLogs(any()) } returns "sphere-file-logs"
        every { logcatCollector.collectSphereOnly(lines = 300) } returns "sphere-logcat"
    }

    @Test fun `worker cancellation during clone rebind propagates`() = runTest {
        every { auth.getToken() } returns "copied-access-token"
        val stopped = CancellationException("worker stopped")
        coEvery { registrationGuard.ensureRegistered() } throws stopped

        try {
            worker().doWork()
            throw AssertionError("Cancellation must reach WorkManager")
        } catch (actual: CancellationException) {
            assertEquals(stopped.message, actual.message)
        }
    }
}
