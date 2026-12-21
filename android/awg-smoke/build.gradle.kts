plugins {
    alias(libs.plugins.android.application)
    alias(libs.plugins.kotlin.android)
    alias(libs.plugins.kotlin.serialization)
}
val sharedSources = tasks.register<Copy>("stageSharedVpnSources") {
    from(rootProject.file("app/src/main/kotlin")) {
        include("com/sphereplatform/agent/vpn/AppScopedVpnPreparation.kt", "com/sphereplatform/agent/vpn/AppScopedVpnSession.kt",
            "com/sphereplatform/agent/vpn/SelectedUidGuard.kt", "com/sphereplatform/agent/commands/BoundedProcessRunner.kt",
            "com/sphereplatform/agent/compat/ProcessCompat.kt")
    }
    into(layout.buildDirectory.dir("generated/sharedVpn"))
}
android {
    namespace = "com.sphereplatform.awgprobe"
    compileSdk = 35
    defaultConfig { applicationId = "com.sphereplatform.awgprobe"; minSdk = 23; targetSdk = 35; versionCode = 1; versionName = "0.1-diagnostic" }
    providers.gradleProperty("sphereProbeAbi").orNull?.let { abi ->
        require(abi in setOf("x86", "x86_64", "arm64-v8a", "armeabi-v7a"))
        defaultConfig.ndk.abiFilters.add(abi)
    }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
        isCoreLibraryDesugaringEnabled = true
    }
    kotlinOptions { jvmTarget = "17" }
    sourceSets.getByName("main").java.srcDir(layout.buildDirectory.dir("generated/sharedVpn"))
}
tasks.named("preBuild").configure { dependsOn(sharedSources) }
androidComponents.beforeVariants(androidComponents.selector().withBuildType("release")) { it.enable = false }
// Separate disposable test app; it has no Sphere enrollment, VpnService or UI.
dependencies {
    coreLibraryDesugaring("com.android.tools:desugar_jdk_libs_nio:2.1.5")
    implementation(project(":awg-sdk"))
    implementation(libs.androidx.core.ktx)
    implementation(libs.kotlinx.coroutines.android)
    implementation(libs.kotlinx.serialization.json)
}
