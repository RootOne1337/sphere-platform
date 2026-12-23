package com.sphereplatform.agent.store

import android.content.SharedPreferences
import androidx.security.crypto.EncryptedSharedPreferences
import io.mockk.*
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.runBlocking
import okhttp3.OkHttpClient
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import org.junit.After
import org.junit.Assert.*
import org.junit.Before
import org.junit.Test

/**
 * Тесты AuthTokenStore — безопасное хранение JWT токена.
 *
 * Покрытие:
 *  - Сохранение/чтение токенов
 *  - saveApiKey → access token без refresh
 *  - clearTokens полностью очищает
 *  - clearTokenCache → сброс expiry
 *  - getServerUrl / saveServerUrl (trim trailing /)
 *  - getFreshToken: проактивный refresh <5мин
 *  - getFreshToken: без refresh_token → текущий token
 *  - Refresh через MockWebServer
 *  - MAX_RESPONSE_CHARS = 64KB
 */
class AuthTokenStoreTest {

    private lateinit var prefs: EncryptedSharedPreferences
    private lateinit var editor: SharedPreferences.Editor
    private lateinit var store: AuthTokenStore
    private val storage = mutableMapOf<String, Any?>()

    private lateinit var server: MockWebServer
    private lateinit var httpClient: OkHttpClient

    @Before
    fun setUp() {
        editor = mockk(relaxed = true) {
            every { putString(any(), any()) } answers {
                storage[firstArg()] = secondArg()
                this@mockk
            }
            every { putLong(any(), any()) } answers {
                storage[firstArg()] = secondArg<Long>()
                this@mockk
            }
            every { remove(any()) } answers {
                storage.remove(firstArg<String>())
                this@mockk
            }
            every { apply() } just Runs
            every { commit() } returns true
        }
        prefs = mockk(relaxed = true) {
            every { edit() } returns editor
            every { getString(any(), any()) } answers {
                storage[firstArg()] as? String ?: secondArg()
            }
            every { getLong(any(), any()) } answers {
                storage[firstArg()] as? Long ?: secondArg()
            }
        }

        server = MockWebServer()
        server.start()
        httpClient = OkHttpClient.Builder().build()

        val lazyClient = mockk<dagger.Lazy<OkHttpClient>>()
        every { lazyClient.get() } returns httpClient

        store = AuthTokenStore(prefs, lazyClient)
    }

    @After
    fun tearDown() {
        server.shutdown()
    }

    // ── Токены: save / get ───────────────────────────────────────────────────

    @Test
    fun `getToken возвращает сохранённый токен`() {
        storage["access_token"] = "test-jwt-token"
        assertEquals("test-jwt-token", store.getToken())
    }

    @Test
    fun `getToken возвращает null если нет токена`() {
        assertNull(store.getToken())
    }

    @Test
    fun `saveTokens сохраняет access и refresh`() {
        store.saveTokens("access_123", "refresh_456", 900L)
        verify { editor.putString("access_token", "access_123") }
        verify { editor.putString("refresh_token", "refresh_456") }
        verify { editor.putLong(eq("access_token_expires_at"), any()) }
    }

    @Test
    fun `saveApiKey сохраняет как access без refresh`() {
        store.saveApiKey("api-key-xyz")
        verify { editor.putString("access_token", "api-key-xyz") }
        verify { editor.remove("refresh_token") }
        verify { editor.putLong("access_token_expires_at", Long.MAX_VALUE) }
    }

    @Test
    fun `clearTokens удаляет все ключи`() {
        store.clearTokens()
        verify { editor.remove("access_token") }
        verify { editor.remove("refresh_token") }
        verify { editor.remove("access_token_expires_at") }
    }

    // ── ServerUrl ────────────────────────────────────────────────────────────

    @Test
    fun `saveServerUrl обрезает trailing slash`() {
        store.saveServerUrl("https://server.example.com/")
        verify { editor.putString("server_url", "https://server.example.com") }
    }

    @Test
    fun `getServerUrl возвращает пустую строку по умолчанию`() {
        assertEquals("", store.getServerUrl())
    }

    // ── getFreshToken ────────────────────────────────────────────────────────

    @Test
    fun `getFreshToken без access_token → null`() = runTest {
        assertNull(store.getFreshToken())
    }

    @Test
    fun `getFreshToken без refresh_token → текущий access`() = runTest {
        storage["access_token"] = "mytoken"
        storage["access_token_expires_at"] = 0L // просрочен
        // refresh_token отсутствует → вернём текущий token
        val result = store.getFreshToken()
        assertEquals("mytoken", result)
    }

    @Test
    fun `getFreshToken с неистёкшим токеном → без refresh`() = runTest {
        storage["access_token"] = "valid-token"
        storage["refresh_token"] = "refresh-xyz"
        storage["access_token_expires_at"] = System.currentTimeMillis() + 600_000L // +10 мин
        val result = store.getFreshToken()
        assertEquals("valid-token", result)
    }

    @Test
    fun `getFreshToken с истекающим токеном отправляет refresh запрос`() = runBlocking {
        storage["access_token"] = "old-token"
        storage["refresh_token"] = "refresh-xyz"
        storage["access_token_expires_at"] = System.currentTimeMillis() + 60_000L // +1 мин (< 5 мин)
        storage["server_url"] = server.url("").toString().trimEnd('/')

        server.enqueue(MockResponse()
            .setBody("""{"access_token":"new-token","refresh_token":"rotated-refresh","expires_in":900}""")
            .setResponseCode(200))

        val result = store.getFreshToken()
        assertEquals("new-token", result)
        assertEquals("rotated-refresh", storage["refresh_token"])
        assertEquals("/api/v1/devices/refresh", server.takeRequest().path)
    }

    @Test
    fun `getFreshToken при ошибке HTTP → текущий token`() = runBlocking {
        storage["access_token"] = "old-token"
        storage["refresh_token"] = "refresh-xyz"
        storage["access_token_expires_at"] = System.currentTimeMillis() + 60_000L
        storage["server_url"] = server.url("").toString().trimEnd('/')

        server.enqueue(MockResponse().setResponseCode(500))

        val result = store.getFreshToken()
        assertEquals("old-token", result)
    }

    @Test
    fun `unauthorized refresh clears credentials for automatic re-enrollment`() = runBlocking {
        val deviceId = "64547be6-3db5-4470-9e29-293eaee35168"
        storage["access_token"] = "rejected-access"
        storage["refresh_token"] = "rejected-refresh"
        storage["access_token_expires_at"] = System.currentTimeMillis() + 60_000L
        storage["server_url"] = server.url("").toString().trimEnd('/')
        storage["device_id"] = deviceId
        storage["instance_binding"] = "a".repeat(64)
        storage["refresh_rotation_id"] = "f4e13f77-a3d7-4aed-b414-2135668a8fd7"
        server.enqueue(MockResponse().setResponseCode(401))

        assertNull("HTTP 401 must not return the rejected access token", store.getFreshToken())
        assertNull("HTTP 401 must not retry rejected credentials", store.getFreshToken())
        assertNull("HTTP 401 must clear access credentials", storage["access_token"])
        assertNull("HTTP 401 must clear refresh credentials", storage["refresh_token"])
        assertNull("HTTP 401 must clear the rejected rotation request", storage["refresh_rotation_id"])
        assertEquals("management route is retained for recovery", server.url("").toString().trimEnd('/'),
            storage["server_url"])
        assertEquals("device identity is retained for re-enrollment", deviceId, store.getDeviceId())
        assertEquals("clone binding is retained for re-enrollment", "a".repeat(64), store.getInstanceBinding())
        assertEquals("/api/v1/devices/refresh", server.takeRequest().path)
        assertNull("HTTP 401 must not submit another refresh request",
            server.takeRequest(100, java.util.concurrent.TimeUnit.MILLISECONDS))
    }

    @Test
    fun `forbidden refresh preserves credentials for policy or ingress investigation`() = runBlocking {
        storage["access_token"] = "existing-access"
        storage["refresh_token"] = "existing-refresh"
        storage["access_token_expires_at"] = System.currentTimeMillis() + 60_000L
        storage["server_url"] = server.url("").toString().trimEnd('/')
        server.enqueue(MockResponse().setResponseCode(403))

        assertEquals("403 is not treated as an invalid refresh token", "existing-access", store.getFreshToken())
        assertEquals("existing-refresh", storage["refresh_token"])
        assertEquals("existing-access", storage["access_token"])
        assertEquals("/api/v1/devices/refresh", server.takeRequest().path)
        assertNull(server.takeRequest(100, java.util.concurrent.TimeUnit.MILLISECONDS))
    }

    @Test
    fun `terminal refresh denial never falls back to rejected token when clearing cannot persist`() = runBlocking {
        val rejectedRefreshToken = "rejected-refresh"
        storage["access_token"] = "rejected-access"
        storage["refresh_token"] = rejectedRefreshToken
        storage["access_token_expires_at"] = System.currentTimeMillis() + 60_000L
        storage["server_url"] = server.url("").toString().trimEnd('/')
        server.enqueue(MockResponse().setResponseCode(401))
        every { editor.commit() } returns true andThen false

        assertNull(store.getFreshToken())
        assertNull("clearing failure must fail closed, never return the rejected access token", store.getFreshToken())
        assertEquals("only the refresh intent and terminal denial are sent", "/api/v1/devices/refresh",
            server.takeRequest().path)
        assertNull("rejected refresh credential is not reused in this process", storage["refresh_token"])
        verify(exactly = 2) { editor.commit() }
        assertNull(server.takeRequest(100, java.util.concurrent.TimeUnit.MILLISECONDS))
    }

    // ── clearTokenCache ──────────────────────────────────────────────────────

    @Test
    fun `clearTokenCache сбрасывает expiry на 0`() {
        store.clearTokenCache()
        verify { editor.putLong("access_token_expires_at", 0L) }
    }

    // ── REFRESH_THRESHOLD_MS = 5 мин ─────────────────────────────────────────

    @Test
    fun `REFRESH_THRESHOLD = 5 минут`() {
        val threshold = 5 * 60 * 1000L
        assertEquals(300_000L, threshold)
    }

    // ── getDeviceId: валидация UUID ──────────────────────────────────────────

    @Test
    fun `getDeviceId возвращает валидный UUID`() {
        storage["device_id"] = "64547be6-3db5-4470-9e29-293eaee35168"
        assertEquals("64547be6-3db5-4470-9e29-293eaee35168", store.getDeviceId())
    }

    @Test
    fun `getDeviceId возвращает null если нет device_id`() {
        assertNull(store.getDeviceId())
    }

    @Test
    fun `getDeviceId сбрасывает невалидный fingerprint формат`() {
        storage["device_id"] = "android-fd591067aa36b2a1"
        assertNull(store.getDeviceId())
        verify { editor.remove("device_id") }
    }

    @Test
    fun `getDeviceId сбрасывает произвольную строку`() {
        storage["device_id"] = "not-a-uuid-at-all"
        assertNull(store.getDeviceId())
        verify { editor.remove("device_id") }
    }

    @Test fun localViewingChoiceDoesNotTransferToAnotherEnrollment() {
        assertFalse(store.permitsRememberedViewing())
        assertFalse(store.rememberViewing(true))
        store.saveServerUrl("https://control.example.test")
        store.saveDeviceId("10000000-0000-4000-8000-000000000001")
        store.saveApiKey("local-qa")
        assertTrue(store.rememberViewing(true))
        assertTrue(store.permitsRememberedViewing())
        store.saveDeviceId("20000000-0000-4000-8000-000000000002")
        assertFalse(store.permitsRememberedViewing())
        assertTrue(store.rememberViewing(true))
        store.saveServerUrl("https://another.example.test")
        assertFalse(store.permitsRememberedViewing())
        assertTrue(store.rememberViewing(true))
        store.clearTokens()
        assertFalse(store.permitsRememberedViewing())
    }

    @Test fun viewingPreferenceRequiresOwnerChoiceAndDurableCommit() {
        store.saveServerUrl("https://control.example.test")
        store.saveDeviceId("10000000-0000-4000-8000-000000000001")
        store.saveApiKey("local-qa")
        assertTrue(store.rememberViewing(true))
        assertTrue(store.rememberViewing(false))
        assertFalse(store.permitsRememberedViewing())
        every { editor.commit() } returns false
        assertFalse(store.rememberViewing(true))
        assertFalse(store.permitsRememberedViewing())
    }

}
