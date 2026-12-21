package com.sphereplatform.agent.provisioning

import com.sphereplatform.agent.compat.awaitExit
import com.sphereplatform.agent.compat.terminate
import android.content.Context
import android.os.Build
import android.content.SharedPreferences
import android.provider.Settings
import dagger.hilt.android.qualifiers.ApplicationContext
import java.io.IOException
import java.security.MessageDigest
import java.util.concurrent.TimeUnit
import javax.inject.Inject
import javax.inject.Singleton

/**
 * Clone-resistant binding using the emulator's VM serial, read through Android's
 * unprivileged getprop interface. Ambiguous MAC-only fallback is intentionally
 * rejected: a cloned emulator image can duplicate both its Android ID and NIC.
 * The stock Android Emulator may hide the VM serial or derive it from a host
 * port. For new stock AVDs, bind the hypervisor AVD name and the app-scoped
 * Android ID together. Neither value alone identifies an AVD across hosts.
 * A bitwise VM clone that also duplicates the serial still requires a unique
 * hypervisor identity; the app cannot synthesize one safely from copied state.
 */
@Singleton
class InstanceBindingReader internal constructor(
    private val prefs: SharedPreferences,
    private val androidId: () -> String?,
    private val isEmulator: Boolean = false,
    private val virtualSerial: () -> String? = { null },
    private val avdName: () -> String? = { null },
) {
    @Inject constructor(@ApplicationContext context: Context) : this(
        context.getSharedPreferences("sphere_instance_binding", Context.MODE_PRIVATE),
        { Settings.Secure.getString(context.contentResolver, Settings.Secure.ANDROID_ID) },
        isStockAvd() || Build.SUPPORTED_ABIS.any { it == "x86" || it == "x86_64" },
        { readVirtualSerial() },
        { if (isStockAvd()) readProperty("ro.kernel.qemu.avd_name", "ro.boot.qemu.avd_name") else null },
    )

    private data class Binding(val value: String, val version: Int)

    private var cached: Binding? = null

    /** Raw hardware values stay on-device; only the SHA-256 binding is sent. */
    @Synchronized
    fun read(): String = binding().value

    /** Sent with registration so the server can migrate v1 clones exactly once. */
    @Synchronized
    fun version(): Int = binding().version

    @Synchronized
    private fun binding(): Binding {
        cached?.let { return it }
        val persistedSource = prefs.getString("source_v2", null)
        val emulatorBinding = isEmulator || persistedSource?.startsWith("emulator_") == true
        // A temporary missing serial must never silently change an enrolled VM's identity.
        val avd = if (emulatorBinding && (persistedSource == null || persistedSource == "emulator_avd")) {
            avdName()?.trim()?.takeIf { normalizeVirtualSerial(it) != null }
        } else null
        val source = when {
            persistedSource == "emulator_avd" || avd != null -> "emulator_avd"
            emulatorBinding -> "emulator_serial"
            else -> persistedSource ?: "android_id"
        }

        val material = when (source) {
            "emulator_serial" -> "serial:${requireSerial(normalizeVirtualSerial(virtualSerial()))}"
            "emulator_avd" -> {
                if (avd == null) throw IOException("Android Emulator name unavailable for instance binding")
                "avd:${avd.length}:$avd|android-id:${requireAndroidId()}"
            }
            "android_id" -> "android-id:${requireAndroidId()}"
            else -> throw IOException("Unsupported instance binding source")
        }

        if (persistedSource != source && !prefs.edit().putString("source_v2", source).commit()) {
            throw IOException("Cannot persist instance binding source")
        }
        return Binding(digest("sphere-instance-binding-v2|$source|$material"), CURRENT_VERSION)
            .also { cached = it }
    }

    private fun requireAndroidId(): String = androidId()?.takeIf {
        it.isNotBlank() && it != "9774d56d682e549c" && !it.all { ch -> ch == '0' }
    } ?: throw IOException("Android ID unavailable for instance binding")

    companion object {
        private fun isStockAvd() = Build.HARDWARE in setOf("ranchu", "goldfish") &&
            (Build.PRODUCT.startsWith("sdk") || Build.PRODUCT.startsWith("aosp_"))

        const val CURRENT_VERSION = 2

        private fun requireSerial(value: String?): String = value
            ?: throw IOException("Stable emulator VM serial unavailable; refusing ambiguous clone identity")

        internal fun normalizeVirtualSerial(raw: String?): String? {
            val value = raw?.trim()?.lowercase() ?: return null
            if (value.length !in 3..128 || value in setOf("unknown", "none", "null", "n/a", "unset")) return null
            if (value.all { it == '0' || it == ':' || it == '-' }) return null
            if (!value.matches(Regex("[a-z0-9][a-z0-9._:-]{1,127}"))) return null
            return value
        }

        internal fun digest(value: String): String = MessageDigest.getInstance("SHA-256")
            .digest(value.toByteArray(Charsets.UTF_8)).joinToString("") { "%02x".format(it) }

        private fun readVirtualSerial(): String? = readProperty("ro.boot.serialno", "ro.serialno")

        private fun readProperty(vararg names: String): String? {
            for (property in names) {
                val value = runCatching {
                    val process = ProcessBuilder("/system/bin/getprop", property)
                        .redirectErrorStream(true).start()
                    if (!process.awaitExit(1500, TimeUnit.MILLISECONDS)) {
                        process.terminate()
                        null
                    } else {
                        process.inputStream.bufferedReader().use { it.readLine()?.trim() }
                    }
                }.getOrNull()
                if (normalizeVirtualSerial(value) != null) return value
            }
            return null
        }
    }
}
