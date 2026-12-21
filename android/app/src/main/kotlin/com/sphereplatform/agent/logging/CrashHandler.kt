package com.sphereplatform.agent.logging

import android.content.Context
import java.io.File
import java.io.PrintWriter
import java.io.RandomAccessFile
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

/**
 * CrashHandler — записывает стектрейс необработанных исключений в файл
 * до завершения процесса.
 *
 * Устанавливается в [com.sphereplatform.agent.SphereApp.attachBaseContext]
 * (до инициализации Hilt), чтобы ловить краши при создании DI-графа.
 *
 * Файл: `/data/data/<pkg>/files/sphere_crash.log`. Он остаётся доступен
 * локально через `ldconsole pull` / `adb pull` и загружается следующим успешным
 * циклом [com.sphereplatform.agent.workers.LogUploadWorker].
 */
object CrashHandler {

    private const val CRASH_LOG_FILE = "sphere_crash.log"
    /** Максимальный размер файла крашей — обрезаем начало при переполнении. */
    private const val MAX_FILE_SIZE = 256 * 1024L // 256 KB

    internal fun crashLogFile(context: Context): File = File(context.filesDir, CRASH_LOG_FILE)

    /**
     * Устанавливает Thread.UncaughtExceptionHandler.
     * Сохраняет оригинальный handler и вызывает его ПОСЛЕ записи в файл,
     * чтобы системный диалог "приложение остановлено" сработал как обычно.
     */
    fun install(context: Context) {
        val appContext = context.applicationContext ?: context
        val defaultHandler = Thread.getDefaultUncaughtExceptionHandler()

        Thread.setDefaultUncaughtExceptionHandler { thread, throwable ->
            writeCrashLog(appContext, thread, throwable)
            // Вызываем стандартный handler (системный диалог + убийство процесса)
            defaultHandler?.uncaughtException(thread, throwable)
        }
    }

    /**
     * Записывает стектрейс в файл. Метод намеренно примитивен —
     * никаких зависимостей от DI, Timber, корутин. Только java.io.
     */
    private fun writeCrashLog(context: Context, thread: Thread, throwable: Throwable) {
        try {
            val crashFile = crashLogFile(context)

            // Формируем запись
            val timestamp = SimpleDateFormat(
                "yyyy-MM-dd'T'HH:mm:ss.SSS",
                Locale.US,
            ).format(Date())
            val sw = FileLoggingTree.BoundedLogWriter(48 * 1024)
            throwable.printStackTrace(PrintWriter(sw))

            val entry = buildString {
                append("=== CRASH $timestamp thread=${thread.name.take(128)} ===\n")
                append(sw.text)
                if (sw.truncated) append("\n[trace truncated]")
                append("\n\n")
            }

            appendCrash(crashFile, DiagnosticFilter.clean(entry).toByteArray(Charsets.UTF_8))
        } catch (_: Exception) {
            // Если даже запись крашлога не удалась — ничего не делаем,
            // нельзя бросать исключение из UncaughtExceptionHandler.
        }
    }

    internal fun appendCrash(file: File, entry: ByteArray) {
        require(entry.size <= MAX_FILE_SIZE)
        RandomAccessFile(file, "rw").use { stream ->
            if (stream.length() + entry.size > MAX_FILE_SIZE) {
                val tail = ByteArray((MAX_FILE_SIZE - entry.size).toInt())
                stream.seek(stream.length() - tail.size)
                stream.readFully(tail)
                // Preserve whole lines of the most recent trace even at UTF-8 boundaries.
                val offset = tail.indexOf(10.toByte()).let { if (it < 0) tail.size else it + 1 }
                stream.seek(0)
                stream.write(tail, offset, tail.size - offset)
                stream.setLength(stream.filePointer)
            }
            stream.seek(stream.length())
            stream.write(entry)
        }
    }
}
