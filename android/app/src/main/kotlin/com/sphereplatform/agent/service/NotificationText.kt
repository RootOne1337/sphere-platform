package com.sphereplatform.agent.service

import android.app.LocaleManager
import android.content.Context
import android.content.res.Configuration
import android.os.Build

/** A background service may receive the system locale after the last Activity is destroyed. */
internal fun Context.notificationContext(): Context {
    if (Build.VERSION.SDK_INT < 33) return this
    return try {
        val preferred = getSystemService(LocaleManager::class.java)?.applicationLocales ?: return this
        if (preferred.isEmpty) this else createConfigurationContext(Configuration().apply { setLocales(preferred) })
    } catch (_: RuntimeException) {
        this
    }
}
