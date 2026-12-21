package com.sphereplatform.agent.workers

import android.content.Context
import androidx.hilt.work.HiltWorker
import androidx.work.BackoffPolicy
import androidx.work.Constraints
import androidx.work.CoroutineWorker
import androidx.work.ExistingPeriodicWorkPolicy
import androidx.work.ExistingWorkPolicy
import androidx.work.NetworkType
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.PeriodicWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.WorkerParameters
import com.sphereplatform.agent.logging.CrashHandler
import com.sphereplatform.agent.logging.DiagnosticFilter
import com.sphereplatform.agent.logging.FileLoggingTree
import com.sphereplatform.agent.logging.LogcatCollector
import com.sphereplatform.agent.provisioning.InstanceRegistrationGuard
import com.sphereplatform.agent.store.AuthTokenStore
import dagger.assisted.Assisted
import dagger.assisted.AssistedInject
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import timber.log.Timber
import java.io.File
import java.io.IOException
import java.io.RandomAccessFile
import java.nio.ByteBuffer
import java.nio.charset.CodingErrorAction
import java.nio.charset.StandardCharsets
import java.util.concurrent.ThreadLocalRandom
import java.util.concurrent.TimeUnit

/**
 * LogUploadWorker — периодически загружает накопленные логи на сервер.
 *
 * Расписание: каждые 15 минут при наличии сети.
 * Retry: экспоненциальная backoff (15s, 30s, 1m, ...).
 *
 * Endpoint: POST {serverUrl}/api/v1/logs/upload
 *   Headers: X-API-Key, X-Device-Id
 *   Body: text/plain (лог-строки)
 *
 * @Hilt: AssistedInject + HiltWorkerFactory
 */
@HiltWorker
class LogUploadWorker @AssistedInject constructor(
    @Assisted context: Context,
    @Assisted params: WorkerParameters,
    private val authStore: AuthTokenStore,
    private val instanceRegistrationGuard: InstanceRegistrationGuard,
    private val loggingTree: FileLoggingTree,
    private val logcatCollector: LogcatCollector,
    private val httpClient: OkHttpClient,
) : CoroutineWorker(context, params) {

    private val quotaCooldown = LogUploadCooldown(applicationContext)

    private data class CrashLogSnapshot(
        val file: File,
        val text: String,
        val length: Long,
        val lastModified: Long,
    )

    companion object {
        private const val WORK_NAME = "sphere_log_upload"
        internal const val IMMEDIATE_WORK_NAME = "sphere_log_upload_immediate"
        internal const val CRASH_UPLOAD_WORK_NAME = "sphere_crash_log_upload"
        private const val MAX_CRASH_LOG_BYTES = 128 * 1024
        private const val MAX_IMMEDIATE_JITTER_MS = 120_000L
        // Backend rejects a log entry above 512 KiB. Leave room for its
        // upload separator and keep the entire request below that hard limit.
        private const val MAX_UPLOAD_BYTES = 480 * 1024
        // Periodic, OTA and crash jobs use different WorkManager names in the same process.
        private val uploadMutex = Mutex()

        fun schedule(context: Context) {
            val constraints = Constraints.Builder()
                .setRequiredNetworkType(NetworkType.CONNECTED)
                .build()

            val request = PeriodicWorkRequestBuilder<LogUploadWorker>(15, TimeUnit.MINUTES)
                .setConstraints(constraints)
                .setBackoffCriteria(BackoffPolicy.EXPONENTIAL, 15, TimeUnit.SECONDS)
                .build()

            val workManager = WorkManager.getInstance(context)
            workManager.enqueueUniquePeriodicWork(
                WORK_NAME,
                ExistingPeriodicWorkPolicy.KEEP,
                request,
            )
            Timber.d("LogUploadWorker scheduled (every 15 min)")

            schedulePendingCrashUpload(context, workManager)
        }

        /** Upload a fresh OTA installer result promptly, while spreading fleet callbacks over two minutes. */
        fun scheduleImmediate(context: Context) {
            val constraints = Constraints.Builder()
                .setRequiredNetworkType(NetworkType.CONNECTED)
                .build()
            val request = OneTimeWorkRequestBuilder<LogUploadWorker>()
                .setConstraints(constraints)
                .setInitialDelay(
                    ThreadLocalRandom.current().nextLong(MAX_IMMEDIATE_JITTER_MS + 1),
                    TimeUnit.MILLISECONDS,
                )
                .setBackoffCriteria(BackoffPolicy.EXPONENTIAL, 15, TimeUnit.SECONDS)
                .build()
            WorkManager.getInstance(context).enqueueUniqueWork(
                IMMEDIATE_WORK_NAME,
                ExistingWorkPolicy.KEEP,
                request,
            )
            Timber.d("LogUploadWorker immediate diagnostic upload queued")
        }

        /** Upload a persisted crash on the next process start, without waiting for
         * the 15-minute periodic diagnostics window. WorkManager retries while
         * offline and KEEP coalesces boot/package-replacement bursts.
         */
        internal fun schedulePendingCrashUpload(context: Context) {
            schedulePendingCrashUpload(context, WorkManager.getInstance(context))
        }

        private fun schedulePendingCrashUpload(context: Context, workManager: WorkManager) {
            val crashFile = CrashHandler.crashLogFile(context)
            if (!crashFile.isFile || crashFile.length() == 0L) return

            val constraints = Constraints.Builder()
                .setRequiredNetworkType(NetworkType.CONNECTED)
                .build()
            val request = OneTimeWorkRequestBuilder<LogUploadWorker>()
                .setConstraints(constraints)
                .setBackoffCriteria(BackoffPolicy.EXPONENTIAL, 15, TimeUnit.SECONDS)
                .build()

            workManager.enqueueUniqueWork(
                CRASH_UPLOAD_WORK_NAME,
                ExistingWorkPolicy.KEEP,
                request,
            )
            Timber.i("LogUploadWorker: pending crash upload queued")
        }
    }

    override suspend fun doWork(): Result = uploadMutex.withLock { upload() }

    private suspend fun upload(): Result {
        try {
            // The Android app-data copied by an emulator clone includes the master's
            // tokens. Fail closed before refresh or upload until clone rebind succeeds.
            if (authStore.getToken().isNullOrBlank()) {
                Timber.d("LogUploadWorker: skipped (not enrolled yet)")
                return Result.success()
            }
            instanceRegistrationGuard.ensureRegistered()

            val deviceId = authStore.getDeviceId()
            val routePlan = authStore.connectionRoutesSnapshot()
            val routes = routePlan.urls
                .map { it.trimEnd('/') }
                .filter { it.isNotBlank() }
                .distinct()
            if (routes.isEmpty() || deviceId.isNullOrBlank()) {
                Timber.d("LogUploadWorker: skipped (not enrolled yet)")
                return Result.success()
            }
            if (quotaCooldown.isActive(deviceId)) return Result.retry()

            val crashSnapshot = readCrashLogSnapshot()
            val fileLogs = loggingTree.readRecentLogs(32 * 1024)
            val priorityLifecycleLogs = withoutFileTailDuplicates(
                fileLogs,
                loggingTree.readRecentWebSocketLifecycleLogs(32 * 1024),
            )

            val logs = capUtf8Tail(DiagnosticFilter.clean(buildString {
                append("=== FILE LOGS ===\n")
                append(fileLogs)
                append("\n=== SPHERE LOGCAT ===\n")
                append(logcatCollector.collectSphereOnly(lines = 300))
                append("\n=== PRIORITY WS LIFECYCLE ===\n")
                append(priorityLifecycleLogs)
                append("\n=== RECENT SPHERE CRASH ===\n")
                append(crashSnapshot?.text ?: "No persisted uncaught crash record")
                append("\n=== FILE LOGGER HEALTH ===\n")
                append("dropped_entries_total=${loggingTree.getDroppedEntryCount()} counter_scope=process\n")
                append("write_errors_total=${loggingTree.writeErrorCount()} counter_scope=process\n")
            }))

            val body = logs.toRequestBody("text/plain; charset=utf-8".toMediaType())
            for ((routeIndex, route) in routes.withIndex()) {
                // Refresh on the route being used. If access is expiring while
                // the active origin is down, the signed backup can refresh too.
                val apiKey = authStore.getFreshTokenForRoute(routePlan, route)
                if (apiKey.isNullOrBlank()) {
                    Timber.d("LogUploadWorker: no fresh device credential available")
                    return Result.success()
                }
                currentCoroutineContext().ensureActive()
                if (authStore.getDeviceId() != deviceId) return Result.retry()

                // FIX D3: device_id stays in X-Device-Id rather than the URL,
                // which can otherwise leak into reverse-proxy access logs.
                val request = Request.Builder()
                    .url("$route/api/v1/logs/upload")
                    .addHeader("X-API-Key", apiKey)
                    .addHeader("X-Device-Id", deviceId)
                    .post(body)
                    .build()

                val tryNextRoute = try {
                    httpClient.newCall(request).execute().use { response ->
                        if (response.isSuccessful) {
                            if (crashSnapshot != null &&
                                (authStore.getDeviceId() != deviceId || !deleteUploadedCrashSnapshot(crashSnapshot))) {
                                Timber.w("LogUploadWorker: crash log or device changed during upload; retaining evidence")
                            }
                            Timber.i(
                                "LogUploadWorker: uploaded ${logs.length} bytes " +
                                    "(route_slot=${routeIndex + 1}, HTTP ${response.code})",
                            )
                            return Result.success()
                        }

                        if (response.code == 507) {
                            if (!quotaCooldown.record(deviceId, response.header("Retry-After"))) {
                                Timber.w("LogUploadWorker: could not persist journal quota cooldown")
                            }
                            Timber.w("LogUploadWorker: journal quota full; deferring upload")
                            return Result.retry()
                        }

                        // Never send the same device credential to other routes
                        // after an authentication failure or rate limit. A route
                        // outage can use the remaining signed management routes.
                        if (response.code == 401 || response.code == 403 || response.code == 429) {
                            Timber.w(
                                "LogUploadWorker: upload rejected with HTTP ${response.code} " +
                                    "(route_slot=${routeIndex + 1})",
                            )
                            return Result.retry()
                        }

                        Timber.w(
                            "LogUploadWorker: server returned HTTP ${response.code} " +
                                "(route_slot=${routeIndex + 1})",
                        )
                        response.code == 404 || response.code in 500..599
                    }
                } catch (e: IOException) {
                    Timber.w(
                        "LogUploadWorker: route unavailable " +
                            "(route_slot=${routeIndex + 1}, error=${e.javaClass.simpleName})",
                    )
                    true
                }

                if (!tryNextRoute) return Result.retry()
                if (routeIndex < routes.lastIndex) {
                    Timber.i("LogUploadWorker: trying next saved management route")
                }
            }
            return Result.retry()
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            Timber.w(e, "LogUploadWorker: upload failed")
            return Result.retry()
        }
    }

    private fun readCrashLogSnapshot(): CrashLogSnapshot? {
        val file = CrashHandler.crashLogFile(applicationContext)
        if (!file.isFile) return null
        return runCatching {
            RandomAccessFile(file, "r").use { input ->
                val length = input.length()
                val count = minOf(length, MAX_CRASH_LOG_BYTES.toLong()).toInt()
                val bytes = ByteArray(count)
                input.seek(length - count)
                input.readFully(bytes)
                CrashLogSnapshot(
                    file = file,
                    text = String(bytes, StandardCharsets.UTF_8),
                    length = length,
                    lastModified = file.lastModified(),
                )
            }
        }.onFailure { error ->
            Timber.w(error, "LogUploadWorker: could not read persisted crash record")
        }.getOrNull()
    }

    private fun deleteUploadedCrashSnapshot(snapshot: CrashLogSnapshot): Boolean {
        return runCatching {
            if (!snapshot.file.isFile) return@runCatching true
            // Do not remove a newer record that appeared while the HTTP upload ran.
            if (snapshot.file.length() != snapshot.length ||
                snapshot.file.lastModified() != snapshot.lastModified
            ) return@runCatching false
            snapshot.file.delete() || !snapshot.file.exists()
        }.getOrDefault(false)
    }

    private fun withoutFileTailDuplicates(fileLogs: String, priorityLogs: String): String {
        val fileLifecycleLines = fileLogs.lineSequence()
            .filter { it.contains("ws_lifecycle ") }
            .toSet()
        val missingLines = priorityLogs.lineSequence()
            .filter { it.contains("ws_lifecycle ") && it !in fileLifecycleLines }
            .toList()
        return if (missingLines.isEmpty()) "" else missingLines.joinToString(separator = "\n", postfix = "\n")
    }

    private fun capUtf8Tail(value: String): String {
        val bytes = value.toByteArray(StandardCharsets.UTF_8)
        if (bytes.size <= MAX_UPLOAD_BYTES) return value
        val tail = bytes.copyOfRange(bytes.size - MAX_UPLOAD_BYTES, bytes.size)
        val decoder = StandardCharsets.UTF_8.newDecoder()
            .onMalformedInput(CodingErrorAction.IGNORE)
            .onUnmappableCharacter(CodingErrorAction.IGNORE)
        return decoder.decode(ByteBuffer.wrap(tail)).toString()
    }

}
