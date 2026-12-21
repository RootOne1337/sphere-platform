package com.sphereplatform.agent.commands

import com.sphereplatform.agent.BuildConfig
import android.content.Context
import android.content.Intent
import com.sphereplatform.agent.streaming.StreamQualityMonitor
import com.sphereplatform.agent.streaming.StreamingManager
import com.sphereplatform.agent.ota.OtaUpdateService
import com.sphereplatform.agent.store.AuthTokenStore
import com.sphereplatform.agent.workers.UpdateCheckScheduler
import com.sphereplatform.agent.ws.SphereWebSocketClient
import io.mockk.*
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.test.advanceTimeBy
import kotlinx.coroutines.test.runCurrent
import kotlinx.coroutines.test.runTest
import kotlinx.serialization.json.*
import org.junit.Assert.*
import org.junit.Test
import timber.log.Timber

/** Exercise the production dispatcher through its WebSocket callback. */
@OptIn(ExperimentalCoroutinesApi::class)
class CommandDeliveryTest {
    private val ws = mockk<SphereWebSocketClient>(relaxed = true)
    private val dag = mockk<DagRunner>(relaxed = true)
    private val cache = mockk<ScriptCacheManager>(relaxed = true)
    private val adb = mockk<AdbActionExecutor>(relaxed = true)
    private val messages = mutableListOf<JsonObject>()
    private val callback = slot<((JsonObject) -> Unit)?>()
    private val connected = slot<(() -> Unit)?>()
    private val consent = mockk<com.sphereplatform.agent.service.ConsentRequests>(relaxed = true)
    private val appContext = mockk<Context>(relaxed = true)
    private val updateCheckScheduler = mockk<UpdateCheckScheduler>(relaxed = true)
    private val disk = mutableMapOf<String, String?>()
    private val receipts = ReceiptStoreFixture()
    private fun journal(): CommandJournal {
        val prefs = mockk<androidx.security.crypto.EncryptedSharedPreferences>(relaxed = true)
        val editor = mockk<android.content.SharedPreferences.Editor>(relaxed = true)
        every { prefs.getString(any(), any()) } answers { disk[firstArg()] }
        every { prefs.edit() } returns editor
        every { editor.putString(any(), any()) } answers {
            disk[firstArg()] = secondArg(); editor
        }
        every { editor.commit() } returns true
        return CommandJournal(prefs, receipts.store)
    }

    private fun mockIntentFlags() {
        mockkConstructor(Intent::class)
        every { anyConstructed<Intent>().addFlags(any()) } answers { self as Intent }
    }

    private fun dispatcher(
        scope: kotlinx.coroutines.CoroutineScope,
        streamingManager: StreamingManager = mockk(relaxed = true),
        authStore: AuthTokenStore = mockk(relaxed = true),
        context: Context = appContext,
        otaService: OtaUpdateService = mockk(relaxed = true),
        session: com.sphereplatform.agent.streaming.ScreenShareSession = com.sphereplatform.agent.streaming.ScreenShareSession(),
    ): CommandDispatcher {
        every { ws.onJsonMessage = captureNullable(callback) } just Runs
        every { ws.onConnected = captureNullable(connected) } just Runs
        every { ws.sendJson(capture(messages)) } returns true
        // Canary startup installs/removes this lifecycle callback. Keep the
        // individual mapping mocks strict for the legacy-input assertions.
        every { streamingManager.setInputInvalidationListener(any()) } just Runs
        return CommandDispatcher(ws, adb, dag, cache,
            mockk(relaxed = true), mockk(relaxed = true), authStore,
            otaService, mockk(relaxed = true), mockk(relaxed = true),
            mockk(relaxed = true), scope, streamingManager, context, journal(), updateCheckScheduler, consent = consent, sharing = session)
            .also { it.start() }
    }

    @Test fun authenticatedReconnectQueuesOneUpdateCheckPerServiceLifetime() = runTest {
        val first = dispatcher(backgroundScope)
        connected.captured!!()
        connected.captured!!()
        runCurrent()
        verify(exactly = 1) { updateCheckScheduler.scheduleImmediate() }
        first.stop()

        val restarted = dispatcher(backgroundScope)
        connected.captured!!()
        runCurrent()
        verify(exactly = 2) { updateCheckScheduler.scheduleImmediate() }
        restarted.stop()
    }

    @Test fun discoveredRouteUpdateKeepsFallbackAndReconnectsAfterAcknowledgement() = runTest {
        val authStore = mockk<AuthTokenStore>(relaxed = true)
        every { authStore.connectionRoutesSnapshot() } returnsMany listOf(
            AuthTokenStore.ConnectionRoutes(1, listOf("https://cloudflare.invalid")),
            AuthTokenStore.ConnectionRoutes(2, listOf("https://alternate.invalid", "https://cloudflare.invalid")),
        )
        every { authStore.getServerUrl() } returnsMany listOf(
            "https://cloudflare.invalid", "https://alternate.invalid",
        )
        val dispatcher = dispatcher(backgroundScope, authStore = authStore)
        val update = buildJsonObject {
            put("type", "UPDATE_CONFIG")
            put("command_id", "22222222-2222-4222-8222-222222222222")
            put("signed_at", System.currentTimeMillis() / 1000)
            put("ttl_seconds", 60)
            put("payload", buildJsonObject {
                put("server_url", "https://alternate.invalid")
                put("fallback_server_url", "https://cloudflare.invalid")
            })
        }

        callback.captured!!(update)
        runCurrent()

        verify(exactly = 1) {
            authStore.saveServerRoutes("https://alternate.invalid", "https://cloudflare.invalid")
        }
        verify(exactly = 0) { authStore.saveServerUrl(any()) }
        assertEquals("completed", messages.last()["status"]?.jsonPrimitive?.content)
        verify(exactly = 0) { ws.forceReconnectNow(any()) }

        advanceTimeBy(750)
        runCurrent()
        verifyOrder {
            ws.sendJson(match { it["status"]?.jsonPrimitive?.content == "completed" })
            ws.forceReconnectNow(bypassDebounce = true)
        }
        dispatcher.stop()
    }

    @Test fun unchangedRouteUpdateDoesNotDisconnectHealthySession() = runTest {
        val authStore = mockk<AuthTokenStore>(relaxed = true)
        val currentRoutes = AuthTokenStore.ConnectionRoutes(4, listOf("https://primary.invalid"))
        every { authStore.connectionRoutesSnapshot() } returnsMany listOf(currentRoutes, currentRoutes)
        every { authStore.getServerUrl() } returnsMany listOf(
            "https://primary.invalid", "https://primary.invalid",
        )
        val dispatcher = dispatcher(backgroundScope, authStore = authStore)
        val update = buildJsonObject {
            put("type", "UPDATE_CONFIG")
            put("command_id", "33333333-3333-4333-8333-333333333333")
            put("signed_at", System.currentTimeMillis() / 1000)
            put("ttl_seconds", 60)
            put("payload", buildJsonObject { put("server_url", "https://primary.invalid") })
        }

        callback.captured!!(update)
        runCurrent()
        advanceTimeBy(1_000)
        runCurrent()

        verify(exactly = 1) { authStore.saveServerUrl("https://primary.invalid") }
        verify(exactly = 0) { ws.forceReconnectNow(any()) }
        dispatcher.stop()
    }

    @Test fun routeUpdateReconnectsWhenSelectionChangesEvenIfCandidatesAreUnchanged() = runTest {
        val authStore = mockk<AuthTokenStore>(relaxed = true)
        val sameCandidates = AuthTokenStore.ConnectionRoutes(
            8, listOf("https://tuna.invalid", "https://cloudflare.invalid"),
        )
        every { authStore.connectionRoutesSnapshot() } returnsMany listOf(sameCandidates, sameCandidates)
        // Discovery has already published Tuna as primary, but the authenticated
        // socket is still on Cloudflare. The old code compared only candidate lists
        // and therefore acknowledged the route update without reconnecting.
        every { authStore.getServerUrl() } returnsMany listOf(
            "https://cloudflare.invalid", "https://tuna.invalid",
        )
        val dispatcher = dispatcher(backgroundScope, authStore = authStore)
        val update = buildJsonObject {
            put("type", "UPDATE_CONFIG")
            put("command_id", "88888888-8888-4888-8888-888888888888")
            put("signed_at", System.currentTimeMillis() / 1000)
            put("ttl_seconds", 60)
            put("payload", buildJsonObject {
                put("server_url", "https://tuna.invalid")
                put("fallback_server_url", "https://cloudflare.invalid")
            })
        }

        try {
            callback.captured!!(update)
            runCurrent()

            val result = messages.last()["result"]?.jsonObject
            assertEquals(false, result?.get("route_candidates_changed")?.jsonPrimitive?.booleanOrNull)
            assertEquals(true, result?.get("reconnect_scheduled")?.jsonPrimitive?.booleanOrNull)
            verify(exactly = 0) { ws.forceReconnectNow(any()) }
            advanceTimeBy(750)
            runCurrent()
            verifyOrder {
                ws.sendJson(match { it["status"]?.jsonPrimitive?.content == "completed" })
                ws.forceReconnectNow(bypassDebounce = true)
            }
        } finally {
            dispatcher.stop()
        }
    }

    @Test fun fallbackOnlyRouteChangeDoesNotRestartTheSelectedPrimary() = runTest {
        val authStore = mockk<AuthTokenStore>(relaxed = true)
        every { authStore.connectionRoutesSnapshot() } returnsMany listOf(
            AuthTokenStore.ConnectionRoutes(10, listOf("https://primary.invalid", "https://backup.invalid")),
            AuthTokenStore.ConnectionRoutes(11, listOf("https://primary.invalid", "https://new-backup.invalid")),
        )
        every { authStore.getServerUrl() } returnsMany listOf(
            "https://primary.invalid", "https://primary.invalid",
        )
        val dispatcher = dispatcher(backgroundScope, authStore = authStore)
        val update = buildJsonObject {
            put("type", "UPDATE_CONFIG")
            put("command_id", "99999999-9999-4999-8999-999999999999")
            put("signed_at", System.currentTimeMillis() / 1000)
            put("ttl_seconds", 60)
            put("payload", buildJsonObject {
                put("server_url", "https://primary.invalid")
                put("fallback_server_url", "https://new-backup.invalid")
            })
        }

        try {
            callback.captured!!(update)
            runCurrent()
            advanceTimeBy(1_000)
            runCurrent()

            val result = messages.last()["result"]?.jsonObject
            assertEquals(true, result?.get("route_candidates_changed")?.jsonPrimitive?.booleanOrNull)
            assertEquals(false, result?.get("reconnect_scheduled")?.jsonPrimitive?.booleanOrNull)
            verify(exactly = 0) { ws.forceReconnectNow(any()) }
        } finally {
            dispatcher.stop()
        }
    }

    @Test fun activeStreamStatsAreIncludedInHeartbeatPong() = runTest {
        val streaming = mockk<StreamingManager>(relaxed = true)
        every { streaming.isActive() } returns true
        every { streaming.getStreamQualityTelemetry() } returns com.sphereplatform.agent.streaming.StreamQualitySnapshot(
            true, settings = com.sphereplatform.agent.streaming.StreamQualitySettings("detail", 60, 12_000_000))
        every { streaming.getQualityStats() } returns StreamQualityMonitor.StreamStats(
            currentFps = 17,
            totalFrames = 88,
            totalEncodedBytes = 456_789L,
            keyFrameRatio = 0.125f,
            avgEncodedFrameSizeKb = 5.2f,
            captureThrottleDropsTotal = 23,
            webSocketQueueAttemptsTotal = 30,
            webSocketQueueAcceptedTotal = 29,
            webSocketQueueRejectedTotal = 1,
            webSocketQueueAcceptedBytesTotal = 450_000,
        )

        val dispatcher = dispatcher(backgroundScope, streaming)
        callback.captured!!(buildJsonObject { put("type", "ping"); put("ts", 123.0) })

        val stream = messages.last()["stream"]?.jsonObject
        assertEquals(BuildConfig.VERSION_NAME, messages.last()["agent_version"]?.jsonPrimitive?.content)
        assertEquals(BuildConfig.VERSION_CODE, messages.last()["agent_version_code"]?.jsonPrimitive?.int)
        assertNotNull("active capture telemetry must reach backend", stream)
        assertEquals(2, stream!!["schema_version"]?.jsonPrimitive?.int)
        assertEquals("capture_encoder_ws_queue", stream["stage"]?.jsonPrimitive?.content)
        assertEquals(0, stream["capture_fps"]?.jsonPrimitive?.int)
        assertEquals(0, stream["render_fps"]?.jsonPrimitive?.int)
        assertEquals(0L, stream["capture_frames_total"]?.jsonPrimitive?.long)
        assertEquals(0L, stream["frame_throttle_drops_total"]?.jsonPrimitive?.long)
        assertEquals(23L, stream["capture_throttle_drops_total"]?.jsonPrimitive?.long)
        assertEquals(17, stream["encoder_fps"]?.jsonPrimitive?.int)
        assertEquals("detail", stream["source_quality"]!!.jsonObject["settings"]!!.jsonObject["profile"]!!.jsonPrimitive.content)
        assertEquals(88L, stream["encoded_frames_total"]?.jsonPrimitive?.long)
        assertEquals(456_789L, stream["encoded_bytes_total"]?.jsonPrimitive?.long)
        assertEquals(29L, stream["ws_queue_accepted_total"]?.jsonPrimitive?.long)
        assertEquals(1L, stream["ws_queue_rejected_total"]?.jsonPrimitive?.long)
        dispatcher.stop()
    }

    @Test fun nextHeartbeatCarriesBoundedPreviousTransportFailure() = runTest {
        every { ws.previousFailureEvidence() } returns buildJsonObject {
            put("event", "onFailure")
            put("phase", "authenticated")
            put("route_slot", 0)
            put("route_count", 2)
            put("elapsed_ms", 40_000)
            put("error_type", "EOFException")
            put("age_ms", 1_500)
        }
        val dispatcher = dispatcher(backgroundScope)
        callback.captured!!(buildJsonObject { put("type", "ping"); put("ts", 123.0) })

        val evidence = messages.last()["previous_ws_failure"]?.jsonObject
        assertNotNull("next authenticated PONG must deliver prior failure", evidence)
        assertEquals("EOFException", evidence!!["error_type"]?.jsonPrimitive?.content)
        assertEquals(40_000, evidence["elapsed_ms"]?.jsonPrimitive?.int)
        dispatcher.stop()
    }

    @Test fun viewerPacketsUseOnlyTheApprovedSessionAndMaintainWireOrder() = runTest {
        val session = com.sphereplatform.agent.streaming.ScreenShareSession()
        val owner = Any()
        val events = mutableListOf<Boolean>()
        assertTrue(session.attach(owner, com.sphereplatform.agent.streaming.ScreenShareSession.Mode.UNTIL_STOPPED,
            null) { events.add(session.pendingRequest() != null) })
        val dispatcher = dispatcher(backgroundScope, session = session)
        try {
            listOf("start_stream", "start_stream", "stop_stream", "start_stream").forEach { type ->
                callback.captured!!(buildJsonObject { put("type", type) })
            }
            assertEquals(listOf(true, false, true), events)
            verify(exactly = 0) { appContext.startActivity(any()) }
            verify(exactly = 0) { appContext.stopService(any()) }
            verify(exactly = 0) { consent.request(any()) }
        } finally {
            dispatcher.stop()
        }
        assertEquals(listOf(true, false, true, false), events)
    }

    @Test fun duplicateStartStreamDoesNotRestartActiveCapture() = runTest {
        mockIntentFlags()
        val streaming = mockk<StreamingManager>(relaxed = true)
        every { streaming.isActive() } returns true
        val dispatcher = dispatcher(backgroundScope, streaming)

        try {
            callback.captured!!(buildJsonObject { put("type", "start_stream") })
            runCurrent()

            verify(exactly = 0) { appContext.startActivity(any()) }
            verify(exactly = 0) { consent.request(any()) }
        } finally {
            dispatcher.stop()
            unmockkConstructor(Intent::class)
        }
    }

    @Test fun startStreamRequestsLocalReviewWithoutLaunchingFromTheBackground() = runTest {
        mockIntentFlags()
        val streaming = mockk<StreamingManager>(relaxed = true)
        every { streaming.isActive() } returns false
        val dispatcher = dispatcher(backgroundScope, streaming)

        try {
            callback.captured!!(buildJsonObject { put("type", "start_stream") })
            runCurrent()

            verify(exactly = 0) { appContext.startActivity(any()) }
            verify(exactly = 1) { consent.request(com.sphereplatform.agent.service.ConsentRequests.Kind.SCREEN) }
        } finally {
            dispatcher.stop()
            unmockkConstructor(Intent::class)
        }
    }

    private fun command() = buildJsonObject {
        put("type", "EXECUTE_DAG")
        put("command_id", "11111111-1111-4111-8111-111111111111")
        put("signed_at", System.currentTimeMillis() / 1000)
        put("payload", buildJsonObject { put("dag", buildJsonObject { put("fixture", true) }) })
    }

    private fun otaCommand() = buildJsonObject {
        put("type", "OTA_UPDATE")
        put("command_id", "44444444-4444-4444-8444-444444444444")
        put("signed_at", System.currentTimeMillis() / 1000)
        put("ttl_seconds", 180)
        put("payload", buildJsonObject {
            put("download_url", "https://management.test/update.apk")
            put("version", "1.2.21-dev")
            put("version_code", BuildConfig.VERSION_CODE + 1)
            put("sha256", "a".repeat(64))
        })
    }

    @Test fun reconnectAfterSuccessfulPackageReplacementSendsRecoveredOtaReceipt() = runTest {
        val commandId = "55555555-5555-4555-8555-555555555555"
        journal().claim(
            commandId,
            acknowledgeWhenQueued = true,
            otaTargetVersionCode = BuildConfig.VERSION_CODE,
        )

        val dispatcher = dispatcher(backgroundScope)
        connected.captured!!()
        runCurrent()

        val receipt = messages.single { it["command_id"]?.jsonPrimitive?.content == commandId }
        assertEquals("completed", receipt["status"]?.jsonPrimitive?.content)
        assertEquals(
            BuildConfig.VERSION_CODE,
            receipt["result"]?.jsonObject?.get("installed_version_code")?.jsonPrimitive?.int,
        )
        assertEquals(
            true,
            receipt["result"]?.jsonObject?.get("recovered_after_process_restart")?.jsonPrimitive?.boolean,
        )
        dispatcher.stop()
    }

    @Test fun otaRetryAfterReconnectCannotDownloadOrInstallTwiceOnOneInstance() = runTest {
        val ota = mockk<OtaUpdateService>(relaxed = true)
        val finish = CompletableDeferred<Unit>()
        coEvery { ota.performUpdate(any()) } coAnswers { finish.await() }
        val first = dispatcher(backgroundScope, otaService = ota)
        val update = otaCommand()
        callback.captured!!(update)
        runCurrent()
        callback.captured!!(update)
        runCurrent()
        coVerify(exactly = 1) { ota.performUpdate(any()) }
        finish.complete(Unit)
        runCurrent()
        assertEquals(true, messages.last()["ota_recovery_receipt"]?.jsonPrimitive?.boolean)
        assertEquals("OTA terminal result must remain durable until server commit ACK", 1, journal().pending().size)
        callback.captured!!(buildJsonObject {
            put("type", "result_ack")
            put("command_id", update["command_id"]!!.jsonPrimitive.content)
        })
        runCurrent()
        assertTrue(journal().pending().isEmpty())
        first.stop()

        val restarted = dispatcher(backgroundScope, otaService = ota)
        callback.captured!!(update)
        runCurrent()
        coVerify(exactly = 1) { ota.performUpdate(any()) }
        assertEquals("completed", messages.last()["status"]?.jsonPrimitive?.content)
        restarted.stop()
    }

    @Test fun interruptedOtaAfterProcessRestartReportsUnknownWithoutReinstall() = runTest {
        val ota = mockk<OtaUpdateService>(relaxed = true)
        val finish = CompletableDeferred<Unit>()
        coEvery { ota.performUpdate(any()) } coAnswers { finish.await() }
        val first = dispatcher(backgroundScope, otaService = ota)
        val update = otaCommand()
        callback.captured!!(update)
        runCurrent()
        coVerify(exactly = 1) { ota.performUpdate(any()) }
        first.stop()

        // A new process sees a durable started receipt but cannot know whether
        // the previous process installed the package before it disappeared.
        val restarted = dispatcher(backgroundScope, otaService = ota)
        callback.captured!!(update)
        runCurrent()
        coVerify(exactly = 1) { ota.performUpdate(any()) }
        assertEquals("failed", messages.last()["status"]?.jsonPrimitive?.content)
        assertEquals("execution_outcome_unknown_after_restart", messages.last()["error"]?.jsonPrimitive?.content)
        restarted.stop()
    }

    @Test fun otaTerminalReceiptRemainsPendingWhenSocketCannotQueueIt() = runTest {
        val ota = mockk<OtaUpdateService>(relaxed = true)
        coEvery { ota.performUpdate(any()) } returns Unit
        val dispatcher = dispatcher(backgroundScope, otaService = ota)
        every { ws.sendJson(any()) } returns false
        callback.captured!!(otaCommand())
        runCurrent()
        assertEquals("completed", journal().pending().single()["status"]?.jsonPrimitive?.content)
        dispatcher.stop()
    }

    @Test fun queuedOtaReceiptAfterReconnectStaysPendingUntilServerAcknowledges() = runTest {
        val ota = mockk<OtaUpdateService>(relaxed = true)
        coEvery { ota.performUpdate(any()) } returns Unit
        val first = dispatcher(backgroundScope, otaService = ota)
        every { ws.sendJson(any()) } returns false
        callback.captured!!(otaCommand())
        runCurrent()
        assertEquals(1, journal().pending().size)

        first.stop()
        val restarted = dispatcher(backgroundScope, otaService = ota)
        connected.captured!!()
        runCurrent()
        assertEquals("replayed recovery receipt still awaits durable server ACK", 1, journal().pending().size)
        val receipt = journal().pending().single()
        assertEquals(true, receipt["ota_recovery_receipt"]?.jsonPrimitive?.boolean)
        callback.captured!!(buildJsonObject {
            put("type", "result_ack")
            put("command_id", receipt["command_id"]!!.jsonPrimitive.content)
        })
        runCurrent()
        assertTrue(journal().pending().isEmpty())
        coVerify(exactly = 1) { ota.performUpdate(any()) }
        restarted.stop()
    }

    @Test fun failedDagIsReportedAsFailed() = runTest {
        coEvery { dag.execute(any(), any(), any(), any()) } returns buildJsonObject { put("success", false) }
        val dispatcher = dispatcher(backgroundScope)
        callback.captured!!(command())
        runCurrent()
        assertEquals("failed", messages.last()["status"]?.jsonPrimitive?.content)
        dispatcher.stop()
    }

    @Test fun duplicateActiveDagDoesNotCancelOrExecuteAgain() = runTest {
        val finish = CompletableDeferred<JsonObject>()
        coEvery { dag.execute(any(), any(), any(), any()) } coAnswers { finish.await() }
        val dispatcher = dispatcher(backgroundScope)
        callback.captured!!(command())
        runCurrent()
        callback.captured!!(command())
        runCurrent()
        verify(exactly = 0) { dag.requestCancel() }
        finish.complete(buildJsonObject { put("success", true) })
        runCurrent()
        coVerify(exactly = 1) { dag.execute(any(), any(), any(), any()) }
        dispatcher.stop()
    }

    @Test fun duplicateCompletedDagReplaysResultWithoutExecution() = runTest {
        coEvery { dag.execute(any(), any(), any(), any()) } returns buildJsonObject { put("success", true) }
        val dispatcher = dispatcher(backgroundScope)
        repeat(2) { callback.captured!!(command()); runCurrent() }
        coVerify(exactly = 1) { dag.execute(any(), any(), any(), any()) }
        assertEquals("completed", messages.last()["status"]?.jsonPrimitive?.content)
        assertEquals("DAG requires backend result_ack", 1, journal().pending().size)
        dispatcher.stop()
    }

    @Test fun disconnectedTerminalResultSurvivesDispatcherRestart() = runTest {
        coEvery { dag.execute(any(), any(), any(), any()) } returns buildJsonObject { put("success", false) }
        val dispatcher = dispatcher(backgroundScope)
        every { ws.sendJson(any()) } returns false
        callback.captured!!(command())
        runCurrent()
        val pending = journal().pending().single()
        assertEquals("failed", pending["status"]!!.jsonPrimitive.content)
        dispatcher.stop()
    }

    @Test fun explicitDagPayloadTakesPrecedenceOverStaleCache() = runTest {
        val stale = buildJsonObject { put("account", "previous") }
        val fresh = buildJsonObject { put("account", "current") }
        every { cache.get("script", "same-legacy-hash") } returns ScriptCacheManager.CacheResult.Hit(stale, 0)
        val executed = slot<JsonObject>()
        coEvery { dag.execute(any(), capture(executed), any(), any()) } returns buildJsonObject { put("success", true) }
        val dispatcher = dispatcher(backgroundScope)
        val msg = JsonObject(command() + ("payload" to buildJsonObject {
            put("dag", fresh); put("dag_name", "script"); put("dag_hash", "same-legacy-hash")
        }))
        callback.captured!!(msg)
        runCurrent()
        assertEquals(fresh, executed.captured)
        dispatcher.stop()
    }

    @Test fun uncertainDagOutcomeIsDurableAndDuplicateCannotRerunIt() = runTest {
        coEvery { dag.execute(any(), any(), any(), any()) } throws RootCommandOutcomeUnknownException()
        val dispatcher = dispatcher(backgroundScope)
        repeat(2) { callback.captured!!(command()); runCurrent() }
        coVerify(exactly = 1) { dag.execute(any(), any(), any(), any()) }
        val pending = journal().pending().single()
        assertEquals("failed", pending["status"]!!.jsonPrimitive.content)
        assertTrue(pending["error"]!!.jsonPrimitive.content.contains("unknown"))
        dispatcher.stop()
    }

    @Test fun uncertainLiveTapDoesNotEscapeIntoApplicationScope() = runTest {
        val streaming = mockk<StreamingManager>()
        every { streaming.mapStreamPoints(any()) } answers { firstArg() }
        every { adb.tapRaw(any(), any()) } throws RootCommandOutcomeUnknownException()
        val dispatcher = dispatcher(backgroundScope, streaming)
        callback.captured!!(buildJsonObject { put("type", "touch_tap"); put("x", 10); put("y", 20) })
        runCurrent()
        verify(exactly = 1) { adb.tapRaw(10, 20) }
        dispatcher.stop()
        // runTest also rejects any uncaught child-coroutine failure.
    }

    @Test fun uncertainLiveSwipeDoesNotEscapeIntoApplicationScope() = runTest {
        val streaming = mockk<StreamingManager>()
        every { streaming.mapStreamPoints(any()) } answers { firstArg() }
        every { adb.swipeRaw(any(), any(), any(), any(), any()) } throws RootCommandOutcomeUnknownException()
        val dispatcher = dispatcher(backgroundScope, streaming)
        callback.captured!!(buildJsonObject {
            put("type", "touch_swipe"); put("x1", 1); put("y1", 2); put("x2", 3); put("y2", 4)
        })
        runCurrent()
        verify(exactly = 1) { adb.swipeRaw(1, 2, 3, 4, 300) }
        dispatcher.stop()
    }

    @Test fun inactiveOrResizedLiveCaptureCannotWriteRootInput() = runTest {
        val streaming = mockk<StreamingManager>()
        every { streaming.mapStreamPoints(any()) } returns null
        val dispatcher = dispatcher(backgroundScope, streaming)
        callback.captured!!(buildJsonObject { put("type", "touch_tap"); put("x", 10); put("y", 20) })
        callback.captured!!(buildJsonObject {
            put("type", "touch_swipe"); put("x1", 1); put("y1", 2); put("x2", 3); put("y2", 4)
        })
        runCurrent()
        verify(exactly = 0) { adb.tapRaw(any(), any()) }
        verify(exactly = 0) { adb.swipeRaw(any(), any(), any(), any(), any()) }
        dispatcher.stop()
    }

    @Test fun liveTapUsesCapturedMappingWithoutScalingPhysicalPointTwice() = runTest {
        val streaming = mockk<StreamingManager>()
        every { streaming.mapStreamPoints(any()) } returns listOf(com.sphereplatform.agent.streaming.StreamPoint(240, 135))
        every { adb.tapRaw(any(), any()) } just Runs
        val dispatcher = dispatcher(backgroundScope, streaming)
        callback.captured!!(buildJsonObject { put("type", "touch_tap"); put("x", 320); put("y", 180) })
        runCurrent()
        verify(exactly = 1) { adb.tapRaw(240, 135) }
        verify(exactly = 0) { adb.tap(any(), any()) }
        dispatcher.stop()
    }

    @Test fun failedAcknowledgementWriteKeepsResultAndDoesNotCrashApplicationScope() = runTest {
        coEvery { dag.execute(any(), any(), any(), any()) } returns buildJsonObject { put("success", true) }
        val dispatcher = dispatcher(backgroundScope)
        callback.captured!!(command())
        runCurrent()
        val ack = buildJsonObject {
            put("type", "result_ack"); put("command_id", command().getValue("command_id"))
        }
        receipts.writable = false
        callback.captured!!(ack)
        runCurrent()
        assertEquals(1, journal().pending().size)
        receipts.writable = true
        callback.captured!!(ack)
        runCurrent()
        assertTrue(journal().pending().isEmpty())
        dispatcher.stop()
        // runTest fails on an uncaught exception from the application's launch callback.
    }

    @Test fun backendNoopKeepaliveGetsTransportAckWithoutCommandDispatch() = runTest {
        val warnings = mutableListOf<String>()
        val tree = object : Timber.Tree() {
            override fun log(priority: Int, tag: String?, message: String, t: Throwable?) {
                if (priority >= android.util.Log.WARN) warnings += message
            }
        }
        Timber.plant(tree)
        try {
            val dispatcher = dispatcher(backgroundScope)
            callback.captured!!(buildJsonObject { put("type", "noop"); put("ts", 123.5) })
            runCurrent()
            assertTrue(warnings.none { it.contains("Cannot parse command") })
            assertEquals("keepalive_ack", messages.single()["type"]?.jsonPrimitive?.content)
            assertEquals(123.5, messages.single()["ts"]!!.jsonPrimitive.double, 0.0)
            coVerify(exactly = 0) { dag.execute(any(), any(), any(), any()) }
            dispatcher.stop()
        } finally {
            Timber.uproot(tree)
        }
    }
}
