package com.grabbit.nativeapp

import android.content.ActivityNotFoundException
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.content.res.Configuration
import android.content.res.Resources
import android.graphics.Color
import android.graphics.drawable.ColorDrawable
import android.os.Build
import android.os.Bundle
import android.view.Display
import androidx.activity.ComponentActivity
import androidx.activity.SystemBarStyle
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.result.contract.ActivityResultContracts
import androidx.activity.viewModels
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.core.content.ContextCompat
import androidx.core.splashscreen.SplashScreen.Companion.installSplashScreen
import com.grabbit.nativeapp.engine.Engine
import com.grabbit.nativeapp.engine.EngineRepository
import com.grabbit.nativeapp.engine.allFilesAccessIntent
import com.grabbit.nativeapp.engine.hasAllFilesAccess
import com.grabbit.nativeapp.engine.linkIn
import com.grabbit.nativeapp.engine.notificationPermission
import com.grabbit.nativeapp.engine.storagePermission
import com.grabbit.nativeapp.engine.takeLink
import com.grabbit.nativeapp.ui.LinkViewModel
import com.grabbit.nativeapp.ui.dev.FakeEngine
import com.grabbit.nativeapp.ui.dev.demoPictures

private const val ASKED_NOTIFICATIONS = "asked-notifications"
private const val ASKED_STORAGE = "asked-storage"
private const val FILES_DISMISSED = "files-card-dismissed"

class MainActivity : ComponentActivity() {
    private val links: LinkViewModel by viewModels()
    private lateinit var engine: Engine
    private var demo = false
    private var showFilesCard by mutableStateOf(false)

    // Downloads carry on whatever the answers are, so neither is looked at here.
    private val askPermission = registerForActivityResult(ActivityResultContracts.RequestPermission()) {}

    private val prefs get() = getSharedPreferences("ui", Context.MODE_PRIVATE)

    override fun onCreate(savedInstanceState: Bundle?) {
        installSplashScreen()
        super.onCreate(savedInstanceState)

        demo = BuildConfig.DEMO && intent.getBooleanExtra("demo", false)
        val dark: Boolean? =
            if (demo && intent.hasExtra("dark")) intent.getBooleanExtra("dark", false) else null
        drawEdgeToEdge(dark)
        askForFastestScreen()

        engine = if (demo) fake() else EngineRepository.get(this)

        val screen = if (demo) intent.getStringExtra("screen") else null
        val selection = if (screen == "select") engine.home.value.downloads.take(2).map { it.id } else emptyList()
        // Only the first time: after a rotation the page is already in the view model, and after
        // Android has ended the process it reads the link that was open again.
        if (savedInstanceState != null) {
            links.restore(engine)
        } else {
            when (screen) {
                "link" -> links.open(engine, "https://example.com/video/northern-lights")
                "post" -> links.open(engine, "https://example.com/post/coast")
                "error" -> links.open(engine, "https://example.com/error")
            }
            if (!demo) {
                take(intent)
                askForOldStorage()
            }
        }

        setContent {
            GrabbitApp(
                engine = engine,
                links = links,
                onSubmitLink = { text -> links.open(engine, linkIn(text) ?: text.trim()) },
                onQueued = { askForNotifications() },
                dark = dark,
                showFilesCard = showFilesCard,
                onFilesSettings = { openFileSettings() },
                onFilesDismiss = {
                    prefs.edit().putBoolean(FILES_DISMISSED, true).apply()
                    showFilesCard = false
                },
                initialSelection = selection,
            )
        }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        if (!demo) take(intent)
    }

    override fun onStart() {
        super.onStart()
        tellEngine(visible = true)
    }

    override fun onResume() {
        super.onResume()
        // Looked at again here, as the answer is given on a screen of Android's own.
        showFilesCard = !demo && !prefs.getBoolean(FILES_DISMISSED, false) &&
            allFilesAccessIntent(this) != null && !hasAllFilesAccess()
    }

    override fun onStop() {
        tellEngine(visible = false)
        super.onStop()
    }

    /** Off screen the downloader is not asked how things are. */
    private fun tellEngine(visible: Boolean) {
        when (val current = engine) {
            is EngineRepository -> current.setVisible(visible)
            is FakeEngine -> current.setVisible(visible)
        }
    }

    /** A link or torrent another app sent. */
    private fun take(intent: Intent) {
        takeLink(this, intent)?.let { links.openShared(engine, it) }
    }

    private fun fake(): FakeEngine =
        demoEngine ?: FakeEngine(demoPictures(cacheDir)).also { demoEngine = it }

    private fun drawEdgeToEdge(dark: Boolean?) {
        val isDark: (Resources) -> Boolean = { resources ->
            dark ?: ((resources.configuration.uiMode and Configuration.UI_MODE_NIGHT_MASK) ==
                Configuration.UI_MODE_NIGHT_YES)
        }
        val bars = SystemBarStyle.auto(Color.TRANSPARENT, Color.TRANSPARENT, isDark)
        enableEdgeToEdge(statusBarStyle = bars, navigationBarStyle = bars)
        // A demo that forces light or dark has to repaint what the theme painted.
        if (dark != null) {
            window.setBackgroundDrawable(ColorDrawable(if (dark) 0xFF202127.toInt() else Color.WHITE))
        }
    }

    /** 120 Hz where the screen has it: asked for outright, as what is on now may soon drop. */
    private fun askForFastestScreen() {
        @Suppress("DEPRECATION")
        val screen: Display = (if (Build.VERSION.SDK_INT >= 30) display else windowManager.defaultDisplay)
            ?: return
        val now = screen.mode
        val best = screen.supportedModes
            .filter { it.physicalWidth == now.physicalWidth && it.physicalHeight == now.physicalHeight }
            .maxByOrNull { it.refreshRate } ?: return
        window.attributes = window.attributes.apply { preferredDisplayModeId = best.modeId }
    }

    /** Asked once, at the first download, when the question makes sense. */
    private fun askForNotifications() {
        if (!demo) askOnce(notificationPermission(), ASKED_NOTIFICATIONS)
    }

    /** Android 10 and older reach Downloads through an ordinary permission. */
    private fun askForOldStorage() = askOnce(storagePermission(), ASKED_STORAGE)

    private fun askOnce(permission: String?, asked: String) {
        if (permission == null || prefs.getBoolean(asked, false)) return
        if (ContextCompat.checkSelfPermission(this, permission) == PackageManager.PERMISSION_GRANTED) return
        prefs.edit().putBoolean(asked, true).apply()
        askPermission.launch(permission)
    }

    private fun openFileSettings() {
        val settings = allFilesAccessIntent(this) ?: return
        // A few phones have neither page; there is then nothing to open.
        try {
            startActivity(settings)
        } catch (_: ActivityNotFoundException) {
        }
    }

    private companion object {
        // Kept across rotations, so the demo's list does not start over.
        var demoEngine: FakeEngine? = null
    }
}
