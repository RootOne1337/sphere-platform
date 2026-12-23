import java.util.Properties
import java.util.UUID
import java.util.Base64
import java.net.URI
import java.security.KeyFactory
import java.security.interfaces.RSAPublicKey
import java.security.spec.X509EncodedKeySpec

plugins {
    alias(libs.plugins.android.application)
    alias(libs.plugins.kotlin.android)
    alias(libs.plugins.ksp)
    alias(libs.plugins.hilt)
    alias(libs.plugins.kotlin.serialization)
}

// MockK/Robolectric instrumentation retains class-scoped state in long suites.
// Recycle a bounded, serial worker rather than growing an unlimited test heap.
tasks.withType<org.gradle.api.tasks.testing.Test>().configureEach {
    maxParallelForks = 1
    maxHeapSize = "768m"
    forkEvery = 40
}

// ── Version management ────────────────────────────────────────────────────
val versionProps = Properties()
val versionFile = rootProject.file("version.properties")
if (versionFile.exists()) versionProps.load(versionFile.inputStream())
val appVersionCode = versionProps.getProperty("VERSION_CODE", "10001").toInt()
val appVersionName: String = versionProps.getProperty("VERSION_NAME", "1.0.0")
val enrollmentKey = System.getenv("SPHERE_ENROLLMENT_KEY")?.trim().orEmpty()
val devConfigUrl = System.getenv("SPHERE_CONFIG_URL")?.trim().orEmpty()
val bootstrapConfigured = devConfigUrl.isNotBlank() ||
    System.getenv("SPHERE_CONFIG_MIRROR_URLS")?.split(',')?.any { it.isNotBlank() } == true ||
    System.getenv("SPHERE_DISCOVERY_INSTALLATION_ID")?.isNotBlank() == true ||
    System.getenv("SPHERE_DISCOVERY_PUBLIC_KEY")?.isNotBlank() == true
require(!bootstrapConfigured || enrollmentKey.isNotBlank()) {
    "Signed/configured Android bootstrap requires SPHERE_ENROLLMENT_KEY; refusing to build an APK that cannot enroll"
}

fun javaString(value: String): String = "\"" + value.replace("\\", "\\\\")
    .replace("\"", "\\\"").replace("\r", "\\r").replace("\n", "\\n") + "\""

val discoveryInstallation = System.getenv("SPHERE_DISCOVERY_INSTALLATION_ID") ?: ""
val discoveryPublicKey = System.getenv("SPHERE_DISCOVERY_PUBLIC_KEY") ?: ""
val discoveryKeyId = System.getenv("SPHERE_DISCOVERY_KEY_ID") ?: "sphere-bootstrap-v1"
val signedDiscovery = discoveryInstallation.isNotBlank() || discoveryPublicKey.isNotBlank()
if (signedDiscovery) {
    require(discoveryInstallation.isNotBlank() && discoveryPublicKey.isNotBlank()) {
        "Signed discovery requires both installation ID and public key"
    }
    require(UUID.fromString(discoveryInstallation).toString() == discoveryInstallation)
    val key = KeyFactory.getInstance("RSA").generatePublic(X509EncodedKeySpec(
        Base64.getDecoder().decode(discoveryPublicKey))) as RSAPublicKey
    require(key.modulus.bitLength() in 2048..4096)
    val sources = listOf(System.getenv("SPHERE_CONFIG_URL") ?: "") +
        (System.getenv("SPHERE_CONFIG_MIRROR_URLS") ?: "").split(',')
    val urls = sources.map { it.trim() }.filter { it.isNotEmpty() }.distinct()
    require(urls.isNotEmpty() && urls.size <= 3)
    urls.forEach {
        val uri = URI(it)
        require(uri.scheme == "https" && uri.host != null && uri.userInfo == null && uri.fragment == null)
    }
}

// Never let a release-shaped Gradle task silently emit an unsigned APK/AAB.
// Unit tests and debug builds remain runnable without the production signer.
val requestedAndroidTasks = gradle.startParameter.taskNames
    .filter { it.substringBeforeLast(':', "").removePrefix(":") in setOf("", "app") }
    .map { it.substringAfterLast(':') }
val releaseArtifactRequested = requestedAndroidTasks.any { taskName ->
    taskName == "assemble" || taskName == "build" || taskName == "bundle" ||
        taskName.matches(Regex("(?i)^(assemble|bundle|package|install|build|sign).*Release$"))
}
val appScopedVpnCanary = System.getenv("SPHERE_APP_SCOPED_VPN_CANARY") == "true"
require(!appScopedVpnCanary || System.getenv("SPHERE_AWG_NATIVE_DIR")?.let { file(it).resolve("manifest.json").isFile } == true) {
    "App-scoped VPN canary requires the verified four-ABI native provider manifest"
}
require(!appScopedVpnCanary || !releaseArtifactRequested) {
    "App-scoped VPN is a debug canary until isolated service and lifecycle acceptance"
}
require(System.getenv("SPHERE_STREAM_GPU_BRIDGE") != "true" || !releaseArtifactRequested) {
    "GPU bridge is a debug canary; native acceptance is required before release builds"
}
require(System.getenv("SPHERE_STREAM_PLANAR_INPUT") != "true" || !releaseArtifactRequested) {
    "Planar input is a debug canary; full native and browser acceptance is required before release builds"
}
require(System.getenv("SPHERE_CONTINUOUS_INPUT_CANARY") != "true" || !releaseArtifactRequested) {
    "Continuous input is a debug canary; server/browser ownership and native lifecycle acceptance are required before release"
}
val directProbeCanary = System.getenv("SPHERE_DIRECT_TRANSPORT_CANARY") == "true"
val gpuPlanarInputCanary = System.getenv("SPHERE_STREAM_GPU_PLANAR_INPUT") == "true"
require(!gpuPlanarInputCanary || (!releaseArtifactRequested && directProbeCanary &&
    System.getenv("SPHERE_STREAM_PLANAR_INPUT") == "true" && System.getenv("SPHERE_STREAM_GPU_BRIDGE") != "true")) {
    "GPU planar capture requires debug direct transport and planar input without the GPU Surface bridge"
}
require(!directProbeCanary || !releaseArtifactRequested) {
    "Direct transport is a diagnostic debug canary; release builds require media/control acceptance"
}
val directProbeStunUrl = System.getenv("SPHERE_DIRECT_PROBE_STUN_URL").orEmpty()
require(directProbeStunUrl.isEmpty() || directProbeCanary) {
    "Controlled STUN requires SPHERE_DIRECT_TRANSPORT_CANARY=true"
}
if (directProbeStunUrl.isNotEmpty() && directProbeStunUrl != "stun:stun.cloudflare.com:3478") {
    val match = Regex("^stun:([0-9.]+):([0-9]+)$").matchEntire(directProbeStunUrl)
    val parts = match?.groupValues?.get(1)?.split('.')
    val canonical = parts?.size == 4 && parts.all {
        Regex("^(0|[1-9][0-9]{0,2})$").matches(it) && it.toInt() <= 255
    }
    val privateIp = canonical && (parts!![0].toInt() == 10 ||
        parts[0].toInt() == 172 && parts[1].toInt() in 16..31 ||
        parts[0].toInt() == 192 && parts[1].toInt() == 168)
    val port = match?.groupValues?.get(2).orEmpty()
    require(privateIp && Regex("^[1-9][0-9]{3,4}$").matches(port) && port.toInt() in 1024..65535) {
        "Controlled STUN requires one canonical RFC1918 IPv4 endpoint and port 1024..65535, or the pinned Cloudflare endpoint"
    }
}
require(System.getenv("SPHERE_STREAM_PLANAR_INPUT") != "true" || System.getenv("SPHERE_STREAM_GPU_BRIDGE") != "true") {
    "Select only one experimental capture path"
}
if (releaseArtifactRequested) {
    val signingEnvironment = mapOf(
        "SPHERE_KEYSTORE_PATH" to System.getenv("SPHERE_KEYSTORE_PATH"),
        "SPHERE_KEYSTORE_PASSWORD" to System.getenv("SPHERE_KEYSTORE_PASSWORD"),
        "SPHERE_KEY_ALIAS" to System.getenv("SPHERE_KEY_ALIAS"),
        "SPHERE_KEY_PASSWORD" to System.getenv("SPHERE_KEY_PASSWORD"),
    )
    val missingSigningConfiguration = signingEnvironment.filter { (name, value) ->
        value.isNullOrBlank() || (name == "SPHERE_KEYSTORE_PATH" && !file(value).isFile)
    }.keys
    require(missingSigningConfiguration.isEmpty()) {
        "Release APK/AAB tasks require a configured signing keystore; missing or invalid: " +
            missingSigningConfiguration.joinToString(", ")
    }
}

// Build-specific URL takes precedence without modifying a shared installation's .env.
// Legacy fallback: sync-tunnel-url.sh updates SERVER_PUBLIC_URL in the root .env.
val dotEnvFile = rootProject.file("../.env")
val serverPublicUrl: String = System.getenv("SPHERE_SERVER_URL") ?: if (dotEnvFile.exists()) {
    dotEnvFile.readLines()
        .firstOrNull { it.startsWith("SERVER_PUBLIC_URL=") }
        ?.substringAfter("=")?.trim()?.removeSurrounding("\"")
        ?: "http://10.0.2.2:8000"
} else {
    "http://10.0.2.2:8000"
}

// Optional, debug-only UID firewall matcher for Android kernels without xt_owner.
// Build it from this checkout for each Android ABI. Never accept prebuilt executables.
val vpnUidBpf = System.getenv("SPHERE_VPN_UID_BPF") == "true"
require(!vpnUidBpf || (appScopedVpnCanary && !releaseArtifactRequested)) {
    "The socket UID matcher is restricted to app-scoped VPN debug builds"
}
val guardJni = layout.buildDirectory.dir("generated/uid-guard/jniLibs")
if (vpnUidBpf) {
    val directory = file(requireNotNull(System.getenv("SPHERE_VPN_GUARD_NDK")) {
        "Set SPHERE_VPN_GUARD_NDK to Android NDK r26d"
    })
    val revision = Properties().apply { directory.resolve("source.properties").inputStream().use(::load) }
    require(revision.getProperty("Pkg.Revision") == "26.3.11579264") { "Use NDK r26d for the UID matcher" }
    val host = System.getProperty("os.name").lowercase()
    val compiler = when {
        "windows" in host -> "windows-x86_64/bin/clang.exe"
        "mac" in host -> "darwin-x86_64/bin/clang"
        "linux" in host -> "linux-x86_64/bin/clang"
        else -> error("Unsupported NDK host")
    }
    val clang = directory.resolve("toolchains/llvm/prebuilt/$compiler")
    val source = file("src/uidGuard/uid_matcher.c")
    val compilers = mapOf(
        "armeabi-v7a" to "armv7a-linux-androideabi", "arm64-v8a" to "aarch64-linux-android",
        "x86" to "i686-linux-android", "x86_64" to "x86_64-linux-android",
    ).map { (abi, triple) ->
        val output = guardJni.get().file("$abi/librequire-vpn-uid.so").asFile
        tasks.register<Exec>("compileUidGuard" + abi.replace("-", "").replace("_", "")) {
            inputs.files(source, directory.resolve("source.properties"))
            inputs.property("target", triple)
            outputs.file(output)
            doFirst { output.parentFile.mkdirs() }
            commandLine(clang, "--target=$triple" + "28", "-std=c11", "-D_GNU_SOURCE",
                "-Wall", "-Wextra", "-Werror", "-Os", "-fPIE", "-pie", "-fstack-protector-strong",
                "-D_FORTIFY_SOURCE=2", "-Wl,-z,max-page-size=16384,-z,relro,-z,now,-z,noexecstack",
                "-s", "-o", output, source)
        }
    }
    tasks.matching { it.name.matches(Regex("merge.*DebugJniLibFolders")) }.configureEach { dependsOn(compilers) }
}

android {
    // Execute only from the OS-installed, package-signed native library directory.
    if (vpnUidBpf) {
        sourceSets.getByName("debug").jniLibs.srcDir(guardJni)
        packaging.jniLibs.useLegacyPackaging = true
    }
    namespace = "com.sphereplatform.agent"
    compileSdk = 35
    sourceSets.getByName("main").java.srcDir(
        if (directProbeCanary) "src/directProbe/kotlin" else "src/noDirectProbe/kotlin"
    )
    if (directProbeCanary) sourceSets.getByName("test").java.srcDir("src/directProbeTest/kotlin")
    if (directProbeCanary) sourceSets.getByName("debug").manifest.srcFile("src/directProbe/AndroidManifest.xml")

    defaultConfig {
        applicationId = "com.sphereplatform.agent"
        minSdk = 21
        targetSdk = 35
        versionCode = appVersionCode
        versionName = appVersionName

        // Enterprise build metadata
        buildConfigField("String", "GIT_SHA", "\"${System.getenv("GIT_SHA") ?: "local"}\"")
        // Canary-only until native EGL/codec cadence and cleanup are accepted.
        buildConfigField("boolean", "STREAM_GPU_BRIDGE", (System.getenv("SPHERE_STREAM_GPU_BRIDGE") == "true").toString())
        buildConfigField("boolean", "STREAM_PLANAR_INPUT", (System.getenv("SPHERE_STREAM_PLANAR_INPUT") == "true").toString())
        buildConfigField("boolean", "STREAM_GPU_PLANAR_INPUT", gpuPlanarInputCanary.toString())
        buildConfigField("boolean", "CONTINUOUS_INPUT_CANARY", (System.getenv("SPHERE_CONTINUOUS_INPUT_CANARY") == "true").toString())
        buildConfigField("boolean", "APP_SCOPED_VPN_CANARY", appScopedVpnCanary.toString())
        buildConfigField("boolean", "VPN_UID_BPF", vpnUidBpf.toString())
        manifestPlaceholders["appScopedVpnEnabled"] = appScopedVpnCanary.toString()
        buildConfigField("String", "DIRECT_PROBE_STUN_URL", javaString(directProbeStunUrl))
        buildConfigField("String", "BUILD_TIME", "\"${System.currentTimeMillis()}\"")
        buildConfigField("String", "DEFAULT_FALLBACK_SERVER_URL", "\"${System.getenv("SPHERE_FALLBACK_SERVER_URL") ?: ""}\"")
        buildConfigField("String", "CONFIG_MIRROR_URLS", javaString(System.getenv("SPHERE_CONFIG_MIRROR_URLS") ?: ""))
        buildConfigField("String", "DISCOVERY_INSTALLATION_ID", javaString(discoveryInstallation))
        buildConfigField("String", "DISCOVERY_PUBLIC_KEY", javaString(discoveryPublicKey))
        buildConfigField("String", "DISCOVERY_KEY_ID", javaString(discoveryKeyId))
    }

    // ── Signing (env-var driven, never commit keys to VCS) ───────────────────
    signingConfigs {
        create("release") {
            storeFile = System.getenv("SPHERE_KEYSTORE_PATH")?.let { file(it) }
            storePassword = System.getenv("SPHERE_KEYSTORE_PASSWORD")
            keyAlias = System.getenv("SPHERE_KEY_ALIAS")
            keyPassword = System.getenv("SPHERE_KEY_PASSWORD")
        }
    }

    // ── Build flavors ───────────────────────────────────────────────────
    flavorDimensions += "env"
    productFlavors {
        create("dev") {
            dimension = "env"
            // Separate pilot identity/storage from an already installed dev agent.
            applicationIdSuffix = System.getenv("SPHERE_DEV_APPLICATION_ID_SUFFIX") ?: ".dev"
            versionNameSuffix = "-dev"
            buildConfigField("boolean", "ALLOW_HTTP", "true")
            buildConfigField("String", "FLAVOR_LABEL", "\"dev\"")
            // Isolated dev builds can select their own server, enrollment and discovery.
            buildConfigField("String", "DEFAULT_SERVER_URL", "\"$serverPublicUrl\"")
            // Enrollment keys are injected from a private build environment; never use a stale placeholder.
            buildConfigField("String", "DEFAULT_API_KEY", javaString(enrollmentKey))
            buildConfigField("String", "DEFAULT_DEVICE_ID", "\"\"")
            // Bootstrap routes belong to a specific installation. Never silently
            // fall back to a public legacy environment that may advertise a retired
            // tunnel; pilot builds must pass their signed discovery URL explicitly.
            buildConfigField(
                "String",
                "CONFIG_URL",
                javaString(System.getenv("SPHERE_CONFIG_URL")?.trim().orEmpty()),
            )
        }
        create("enterprise") {
            dimension = "env"
            buildConfigField("boolean", "ALLOW_HTTP", "false")
            buildConfigField("String", "FLAVOR_LABEL", "\"enterprise\"")
            // Enterprise: baked-in defaults are blank — provisioned via MDM or config file
            buildConfigField("String", "DEFAULT_SERVER_URL", "\"\"")
            buildConfigField("String", "DEFAULT_API_KEY", javaString(enrollmentKey))
            buildConfigField("String", "DEFAULT_DEVICE_ID", "\"\"")
            // TZ-12: HTTP Config Endpoint — задаётся при сборке через CI/CD
            buildConfigField("String", "CONFIG_URL", "\"${System.getenv("SPHERE_CONFIG_URL") ?: ""}\"")
        }
    }

    buildTypes {
        release {
            isMinifyEnabled = true
            isShrinkResources = true
            proguardFiles(
                getDefaultProguardFile("proguard-android-optimize.txt"),
                "proguard-rules.pro"
            )
            signingConfig = signingConfigs.getByName("release")
        }
        debug {
            isMinifyEnabled = false
            applicationIdSuffix = ".debug"
            buildConfigField("boolean", "VERBOSE_LOGGING", "true")
        }
    }

    compileOptions {
        isCoreLibraryDesugaringEnabled = true
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    kotlinOptions {
        jvmTarget = "17"
    }

    buildFeatures {
        buildConfig = true
    }
}

dependencies {
    coreLibraryDesugaring("com.android.tools:desugar_jdk_libs_nio:2.1.5")
    implementation(project(":awg-sdk"))
    if (directProbeCanary) implementation("io.getstream:stream-video-webrtc-android:146.7.0")
    // AndroidX
    implementation(libs.androidx.core.ktx)
    implementation(libs.androidx.appcompat)
    implementation(libs.material)
    implementation(libs.androidx.activity.ktx)
    implementation(libs.androidx.lifecycle.runtime)

    // Splash Screen API
    implementation(libs.core.splashscreen)

    // Hilt DI
    implementation(libs.hilt.android)
    ksp(libs.hilt.compiler)

    // WorkManager + Hilt integration
    implementation(libs.work.runtime.ktx)
    implementation(libs.hilt.work)
    ksp(libs.hilt.work.compiler)

    // OkHttp WebSocket
    implementation(libs.okhttp)
    implementation(libs.okhttp.logging)

    // Kotlinx Serialization
    implementation(libs.kotlinx.serialization.json)

    // Coroutines
    implementation(libs.kotlinx.coroutines.android)

    // Encrypted SharedPreferences
    implementation(libs.security.crypto)

    // Logging
    implementation(libs.timber)

    // Lua Engine
    implementation(libs.luaj)

    // ── Testing ────────────────────────────────────────────────────────────
    testImplementation(libs.junit)
    testImplementation(libs.mockk)
    testImplementation(libs.kotlinx.coroutines.test)
    testImplementation(libs.mockwebserver)
    testImplementation(libs.robolectric)
    testImplementation(libs.work.testing)
    testImplementation(libs.turbine)
}
