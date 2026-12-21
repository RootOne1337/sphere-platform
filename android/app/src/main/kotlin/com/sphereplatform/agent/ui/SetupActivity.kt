package com.sphereplatform.agent.ui

import android.Manifest
import android.content.Intent
import androidx.activity.result.contract.ActivityResultContracts
import android.os.Build
import android.os.Bundle
import android.view.View
import android.view.inputmethod.InputMethodManager
import android.widget.Button
import android.widget.TextView
import androidx.appcompat.app.AppCompatActivity
import androidx.core.splashscreen.SplashScreen.Companion.installSplashScreen
import androidx.lifecycle.lifecycleScope
import androidx.work.WorkManager
import com.google.android.material.card.MaterialCardView
import com.google.android.material.chip.Chip
import com.google.android.material.progressindicator.LinearProgressIndicator
import com.google.android.material.textfield.TextInputEditText
import com.google.android.material.textfield.TextInputLayout
import com.sphereplatform.agent.BuildConfig
import com.sphereplatform.agent.R
import com.sphereplatform.agent.provisioning.DeviceRegistrationClient
import com.sphereplatform.agent.provisioning.RegistrationException
import com.sphereplatform.agent.provisioning.ZeroTouchProvisioner
import com.sphereplatform.agent.service.ServiceWatchdog
import com.sphereplatform.agent.store.AuthTokenStore
import com.sphereplatform.agent.workers.AutoEnrollmentWorker
import dagger.hilt.android.AndroidEntryPoint
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import okhttp3.OkHttpClient
import okhttp3.Request
import timber.log.Timber
import java.util.UUID
import java.io.IOException
import javax.inject.Inject

/**
 * SetupActivity — первоначальная настройка и энролмент агента.
 *
 * Flows:
 * 1. **Already enrolled**: токен в AuthTokenStore → сразу запуск сервиса.
 * 2. **Auto-register**: ZeroTouchProvisioner обнаружил конфиг с autoRegister=true
 *    → DeviceRegistrationClient автоматически регистрирует устройство.
 * 3. **Manual enroll**: Server URL + API Key + optional Device ID форма.
 * 4. **QR / deep link**: `sphere://enroll?server=<url>&key=<api_key>&device=<id>`
 *    — парсится из Intent в [onCreate] и [onNewIntent].
 *
 * После энролмента:
 * - Сохраняет server URL, device_id, JWT (access + refresh) в [AuthTokenStore].
 * - Показывает состояние службы и доступные пользователю разрешения.
 */
@AndroidEntryPoint
class SetupActivity : AppCompatActivity() {
    companion object {
        const val REVIEW_SCREEN = "com.sphereplatform.agent.REVIEW_SCREEN"
        private const val ACCESS_REVIEWED = "initial_access_offered"
    }

    @Inject lateinit var authStore: AuthTokenStore
    @Inject lateinit var httpClient: OkHttpClient
    @Inject lateinit var provisioner: ZeroTouchProvisioner
    @Inject lateinit var registrationClient: DeviceRegistrationClient

    @Inject lateinit var dashboardFactory: javax.inject.Provider<AgentDashboard>
    private var dashboard: AgentDashboard? = null
    private val requestNotifications = registerForActivityResult(ActivityResultContracts.RequestPermission()) {
        dashboard?.notificationResult(it)
    }
    private var initialCandidate = false
    private val firstAccess = registerForActivityResult(ActivityResultContracts.StartActivityForResult()) {
        if (it.resultCode == RESULT_OK) finish() else dashboard?.refreshPermissions()
    }

    private lateinit var tilServerUrl: TextInputLayout
    private lateinit var tilApiKey: TextInputLayout
    private lateinit var tilDeviceId: TextInputLayout
    private lateinit var etServerUrl: TextInputEditText
    private lateinit var etApiKey: TextInputEditText
    private lateinit var etDeviceId: TextInputEditText
    private lateinit var btnEnroll: Button
    private lateinit var tvStatus: TextView
    private lateinit var progressBar: LinearProgressIndicator
    private lateinit var cardStatus: MaterialCardView
    private lateinit var chipVersion: Chip
    private lateinit var tvDeviceInfo: TextView

    override fun onCreate(savedInstanceState: Bundle?) {
        installSplashScreen()
        super.onCreate(savedInstanceState)
        val launcher = intent?.action == Intent.ACTION_MAIN &&
            intent?.hasCategory(Intent.CATEGORY_LAUNCHER) == true && intent?.data == null
        if (launcher) {
            val prefs = getPreferences(MODE_PRIVATE)
            val offered = prefs.getBoolean(ACCESS_REVIEWED, false)
            @Suppress("DEPRECATION")
            val fresh = !offered && runCatching {
                val info = packageManager.getPackageInfo(packageName, 0)
                info.firstInstallTime == info.lastUpdateTime
            }.getOrDefault(false)
            initialCandidate = InitialAccessPlan.eligible(launcher, fresh, offered, sharing = false)
        }

        // Already enrolled → launch service immediately
        if (!authStore.getToken().isNullOrBlank() && authStore.getDeviceId() != null) {
            launchAgent()
            return
        }

        setContentView(R.layout.activity_setup)
        protectSystemBars(findViewById(R.id.setupScroll))
        val form = findViewById<View>(R.id.enrollContent)
        val maxWidth = (512 * resources.displayMetrics.density).toInt()
        if (resources.displayMetrics.widthPixels > maxWidth) {
            form.layoutParams = form.layoutParams.apply { width = maxWidth }
        }
        bindViews()

        // A background retry may complete while this screen still shows a network error.
        WorkManager.getInstance(this).getWorkInfosForUniqueWorkLiveData(AutoEnrollmentWorker.WORK_NAME)
            .observe(this) {
                if (!isFinishing && !isDestroyed && !authStore.getToken().isNullOrBlank() &&
                    authStore.getDeviceId() != null) launchAgent()
            }

        // FIX D2: discoverConfig() может вызвать HTTP на config endpoint (5s timeout).
        // Синхронный вызов из onCreate() = ANR на main thread.
        // Выносим в IO-корутину через lifecycleScope.
        lifecycleScope.launch {
            val autoConfig = withContext(Dispatchers.IO) { provisioner.discoverConfig() }
            if (dashboard != null) return@launch
            if (autoConfig != null) {
                etServerUrl.setText(autoConfig.serverUrl)
                showStatus(getString(R.string.setup_discovering), isError = false)
                setLoading(true)
                performAutoEnroll(autoConfig)
                return@launch
            }

            // Check for deep-link / QR enrollment data in the launching Intent
            handleEnrollIntent(intent)
        }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        if (intent.action != Intent.ACTION_MAIN) initialCandidate = false
        if (intent.action == REVIEW_SCREEN) {
            dashboard?.reviewScreenRequest()
            return
        }
        handleEnrollIntent(intent)
    }

    override fun onResume() {
        super.onResume()
        dashboard?.exit?.resumed()
    }

    override fun onUserLeaveHint() {
        super.onUserLeaveHint()
        dashboard?.exit?.userLeft()
    }

    override fun onStop() {
        super.onStop()
        // The foreground service owns the connection independently of this Activity.
        if (!isFinishing && dashboard?.exit?.release(isChangingConfigurations) == true) finish()
    }

    // ── Binding ────────────────────────────────────────────────────────────

    private fun bindViews() {
        tilServerUrl = findViewById(R.id.tilServerUrl)
        tilApiKey    = findViewById(R.id.tilApiKey)
        tilDeviceId  = findViewById(R.id.tilDeviceId)
        etServerUrl  = findViewById(R.id.etServerUrl)
        etApiKey     = findViewById(R.id.etApiKey)
        etDeviceId   = findViewById(R.id.etDeviceId)
        btnEnroll    = findViewById(R.id.btnEnroll)
        tvStatus     = findViewById(R.id.tvStatus)
        progressBar  = findViewById(R.id.progressBar)
        cardStatus   = findViewById(R.id.cardStatus)
        chipVersion  = findViewById(R.id.chipVersion)
        tvDeviceInfo = findViewById(R.id.tvDeviceInfo)

        chipVersion.text = getString(R.string.agent_version, BuildConfig.VERSION_NAME)
        val name = deviceLabel(Build.MANUFACTURER, Build.MODEL) ?: getString(R.string.dashboard_device)
        tvDeviceInfo.text = getString(R.string.agent_device_info, name, Build.VERSION.RELEASE)

        etServerUrl.setText(BuildConfig.DEFAULT_SERVER_URL)
        btnEnroll.setOnClickListener { onEnrollClicked() }
    }

    // ── Zero-touch auto-enrollment ─────────────────────────────────────────

    private suspend fun performAutoEnroll(config: ZeroTouchProvisioner.ProvisionConfig) {
        // Boot/package-replaced workers use the same gate. Waiting for the HTTP
        // registration mutex alone still permits a second enrollment afterwards.
        if (authStore.reuseEnrollmentOrEnroll { performAutoEnrollLocked(config) }) launchAgent()
    }

    private suspend fun performAutoEnrollLocked(config: ZeroTouchProvisioner.ProvisionConfig) {
        // Если autoRegister включён и API-ключ пуст (config_endpoint) → авто-регистрация
        if (config.autoRegisterEnabled && config.apiKey.isBlank()) {
            setLoading(false)
            showStatus(getString(R.string.setup_missing_key), isError = false)
            return
        }

        // Классический flow: API-ключ есть → verify + save
        if (config.apiKey.isNotBlank()) {
            performAutoEnrollWithApiKey(config)
            return
        }

        // Есть server_url но нет API-ключа и нет autoRegister → ручной ввод
        setLoading(false)
        showStatus(getString(R.string.setup_missing_key), isError = false)
    }

    /**
     * Классический auto-enroll: API-ключ уже есть (из конфиг-файла/MDM).
     * Сначала пробуем авто-регистрацию через DeviceRegistrationClient,
     * если не получится — fallback на простую проверку credentials.
     */
    private suspend fun performAutoEnrollWithApiKey(config: ZeroTouchProvisioner.ProvisionConfig) {
        // Сначала пробуем авто-регистрацию (серверу нужен enrollment key)
        val regResult = runCatching {
            registrationClient.register(
                serverUrl = config.serverUrl,
                fallbackServerUrl = config.fallbackServerUrl,
                enrollmentApiKey = config.apiKey,
            )
        }.onFailure { if (it is CancellationException) throw it }

        setLoading(false)
        if (regResult.isSuccess) {
            val reg = regResult.getOrThrow()
            showStatus(
                "Auto-enrolled: ${reg.name} (${if (reg.isNew) "new" else "existing"})",
                isError = false,
            )
            launchAgent()
            return
        }

        // Fallback: ключ может быть не enrollment (нет device:register) → старый flow
        val ex = regResult.exceptionOrNull()
        if (ex is RegistrationException && ex.httpCode == 403) {
            Timber.d("Auto-register: API key lacks device:register, falling back to legacy enroll")
            performLegacyAutoEnroll(config)
            return
        }

        showAutoEnrollmentFailure(ex)
    }

    private fun showAutoEnrollmentFailure(error: Throwable?) {
        if (error is CancellationException) throw error
        val retryable = error is IOException || (error is RegistrationException &&
            (error.httpCode == 408 || error.httpCode == 429 || error.httpCode in 500..599))
        if (retryable) {
            AutoEnrollmentWorker.schedule(this)
            showStatus(getString(R.string.setup_retry), isError = true)
        } else showStatus(getString(R.string.setup_connect_failed), isError = true)
    }

    /**
     * Legacy auto-enroll: сохраняем API-ключ как токен (без JWT).
     * Совместимость с текущими deployment'ами, где enrollment отсутствует.
     */
    private suspend fun performLegacyAutoEnroll(config: ZeroTouchProvisioner.ProvisionConfig) {
        val deviceId = config.deviceId ?: UUID.randomUUID().toString()
        val result = runCatching { verifyCredentials(config.serverUrl, config.apiKey, deviceId) }
        setLoading(false)
        if (result.isSuccess) {
            authStore.saveServerRoutes(config.serverUrl, config.fallbackServerUrl)
            authStore.saveApiKey(config.apiKey)
            authStore.saveDeviceId(deviceId)
            showStatus(getString(R.string.setup_status_success), isError = false)
            launchAgent()
        } else {
            showAutoEnrollmentFailure(result.exceptionOrNull())
        }
    }

    // ── Deep-link (sphere://enroll?server=…&key=…&device=…) ───────────────

    private fun handleEnrollIntent(intent: Intent?) {
        if (dashboard != null || !btnEnroll.isEnabled) return
        val data = intent?.data ?: return
        if (data.scheme != "sphere" || data.host != "enroll") return

        val server = data.getQueryParameter("server")?.takeIf { it.isNotBlank() } ?: return
        val key    = data.getQueryParameter("key")?.takeIf { it.isNotBlank() } ?: return
        val device = data.getQueryParameter("device")

        etServerUrl.setText(server)
        etApiKey.setText(key)
        etDeviceId.setText(device ?: "")
        // An external deep link may prefill the form but cannot authorize a new server.
        showStatus(getString(R.string.setup_initial), isError = false)
    }

    private fun onEnrollClicked() {
        val serverUrl = etServerUrl.text?.toString()?.trim() ?: ""
        val apiKey    = etApiKey.text?.toString()?.trim() ?: ""
        val deviceId  = etDeviceId.text?.toString()?.trim().let {
            if (it.isNullOrBlank()) null else it
        }

        // Validation
        tilServerUrl.error = null
        tilApiKey.error = null

        if (serverUrl.isEmpty() || apiKey.isEmpty()) {
            if (serverUrl.isEmpty()) tilServerUrl.error = getString(R.string.setup_error_empty_fields)
            if (apiKey.isEmpty())    tilApiKey.error    = getString(R.string.setup_error_empty_fields)
            return
        }
        if (!BuildConfig.ALLOW_HTTP && !serverUrl.startsWith("https://")) {
            tilServerUrl.error = getString(R.string.setup_error_invalid_url)
            return
        }

        hideKeyboard()
        setLoading(true)
        showStatus(getString(R.string.setup_status_connecting), isError = false)

        lifecycleScope.launch {
            val alreadyRegistered = authStore.reuseEnrollmentOrEnroll {
                // Пробуем авто-регистрацию через DeviceRegistrationClient
                val regResult = runCatching {
                    registrationClient.register(
                        serverUrl = serverUrl,
                        enrollmentApiKey = apiKey,
                    )
                }

                if (regResult.isSuccess) {
                    setLoading(false)
                    val reg = regResult.getOrThrow()
                    showStatus(
                        getString(R.string.setup_status_success) + " (${reg.name})",
                        isError = false,
                    )
                    launchAgent()
                    return@reuseEnrollmentOrEnroll
                }

                // Fallback: если 403 (нет device:register) → legacy enroll
                val ex = regResult.exceptionOrNull()
                if (ex is RegistrationException && ex.httpCode == 403) {
                    Timber.d("Manual enroll: API key lacks device:register, using legacy flow")
                    val legacyDeviceId = deviceId ?: UUID.randomUUID().toString()
                    val legacyResult = runCatching {
                        verifyCredentials(serverUrl, apiKey, legacyDeviceId)
                    }
                    setLoading(false)
                    if (legacyResult.isSuccess) {
                        showStatus(getString(R.string.setup_status_success), isError = false)
                        authStore.saveServerUrl(serverUrl)
                        authStore.saveApiKey(apiKey)
                        authStore.saveDeviceId(legacyDeviceId)
                        launchAgent()
                    } else {
                        legacyResult.exceptionOrNull()?.let { if (it is CancellationException) throw it }
                        showStatus(getString(R.string.setup_connect_failed), isError = true)
                    }
                    return@reuseEnrollmentOrEnroll
                }

                setLoading(false)
                if (ex is CancellationException) throw ex
                showStatus(getString(R.string.setup_connect_failed), isError = true)
            }
            if (alreadyRegistered) launchAgent()
        }
    }

    /**
     * Verifies credentials by calling [GET /api/v1/devices/me] with the API key.
     * A successful HTTP 200 confirms the key is valid and the server is reachable.
     */
    private suspend fun verifyCredentials(server: String, apiKey: String, deviceId: String) {
        withContext(Dispatchers.IO) {
            val request = Request.Builder()
                .url("$server/api/v1/devices/me")
                .header("X-API-Key", apiKey)
                .header("X-Device-Id", deviceId)
                .build()
            httpClient.newCall(request).execute().use { response ->
                if (!response.isSuccessful && response.code != 404) {
                    // 404 is acceptable — device may not be pre-registered
                    throw IllegalStateException("HTTP ${response.code}: ${response.message}")
                }
            }
        }
    }

    // ── Post-enrollment ───────────────────────────────────────────────────

    private fun launchAgent() {
        if (isFinishing || isDestroyed || dashboard != null) return
        if (::etApiKey.isInitialized) {
            hideKeyboard()
            etApiKey.text?.clear()
        }
        ServiceWatchdog.markEnrolled(this)
        ServiceWatchdog.schedule(this)
        val home = dashboardFactory.get()
        dashboard = home
        home.display(this, ::askForNotifications, ::offerInitialAccess)
        protectSystemBars(findViewById(R.id.homeScroll))
        if (intent?.action == REVIEW_SCREEN) {
            intent.action = null
            home.reviewScreenRequest()
        }
    }

    /** A visible new installation may request access once. Never replay a refusal. */
    private fun offerInitialAccess() {
        if (!initialCandidate || isFinishing || isDestroyed || !hasWindowFocus()) return
        val home = dashboard ?: return
        initialCandidate = false
        val prefs = getPreferences(MODE_PRIVATE)
        if (prefs.getBoolean(ACCESS_REVIEWED, false)) return
        prefs.edit().putBoolean(ACCESS_REVIEWED, true).apply()
        try {
            home.exit.external { firstAccess.launch(Intent(this, InitialAccessActivity::class.java)) }
        } catch (_: RuntimeException) {
            Timber.w("Initial access unavailable. Manual controls remain available.")
        }
    }

    private fun askForNotifications() {
        if (Build.VERSION.SDK_INT >= 33) requestNotifications.launch(Manifest.permission.POST_NOTIFICATIONS)
    }

    private fun protectSystemBars(view: View) {
        if (Build.VERSION.SDK_INT < 35) return
        view.fitsSystemWindows = false
        androidx.core.view.ViewCompat.setOnApplyWindowInsetsListener(view) { root, windowInsets ->
            val inset = windowInsets.getInsets(
                androidx.core.view.WindowInsetsCompat.Type.systemBars() or
                    androidx.core.view.WindowInsetsCompat.Type.displayCutout() or
                    androidx.core.view.WindowInsetsCompat.Type.ime()
            )
            root.setPadding(inset.left, inset.top, inset.right, inset.bottom)
            windowInsets
        }
        androidx.core.view.ViewCompat.requestApplyInsets(view)
    }

    private fun setLoading(loading: Boolean) {
        btnEnroll.isEnabled = !loading
        progressBar.visibility = if (loading) View.VISIBLE else View.GONE
    }

    private fun showStatus(msg: String, isError: Boolean) {
        cardStatus.visibility = View.VISIBLE
        tvStatus.text = msg
        tvStatus.setTextColor(
            androidx.core.content.ContextCompat.getColor(this, if (isError) R.color.brand_error else R.color.brand_primary_light)
        )
    }

    private fun hideKeyboard() {
        currentFocus?.let { view ->
            val imm = androidx.core.content.ContextCompat.getSystemService(this, InputMethodManager::class.java)
            imm?.hideSoftInputFromWindow(view.windowToken, 0)
        }
    }
}
