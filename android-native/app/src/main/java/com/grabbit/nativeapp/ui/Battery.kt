package com.grabbit.nativeapp.ui

import android.annotation.SuppressLint
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.PowerManager
import android.provider.Settings
import android.util.Log
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.derivedStateOf
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.LifecycleResumeEffect
import com.grabbit.nativeapp.BuildConfig
import com.grabbit.nativeapp.engine.EngineRepository

private const val PREFS = "battery"
private const val STARTED = "started" // a real download has been asked for
private const val DONE = "done" // the row was answered; never again

private fun prefs(context: Context) = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)

/** From the service, as a download is asked for: from then on the question makes sense. */
internal fun noteRealDownload(context: Context) {
    prefs(context).edit().putBoolean(STARTED, true).apply()
}

/** True also when Android cannot say, so that nothing is asked. */
private fun exempt(context: Context): Boolean =
    context.getSystemService(PowerManager::class.java)?.isIgnoringBatteryOptimizations(context.packageName) != false

/** Android's own question; failing that, its list of apps. */
@SuppressLint("BatteryLife")
private fun askForExemption(context: Context) {
    val intents = listOf(
        Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS, Uri.parse("package:${context.packageName}")),
        Intent(Settings.ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS),
    )
    for (intent in intents) {
        try {
            context.startActivity(intent)
            return
        } catch (e: RuntimeException) {
            Log.w("GrabbitBattery", "no screen to ask on", e)
        }
    }
}

/**
 * Once ever: asks to be left running, or Android may not let the downloader start again off
 * screen. Nothing at all with made-up downloads, or when already allowed.
 */
@Composable
internal fun BatteryRow(shelf: Shelf) {
    if (BuildConfig.DEMO || shelf.engine !is EngineRepository) return
    val context = LocalContext.current
    val busy by remember(shelf) { derivedStateOf { shelf.busy.isNotEmpty() } }
    var show by remember { mutableStateOf(false) }
    // Looked at again on the way back from Android's screen.
    LifecycleResumeEffect(busy) {
        val kept = prefs(context)
        if (busy) noteRealDownload(context)
        show = kept.getBoolean(STARTED, false) && !kept.getBoolean(DONE, false) && !exempt(context)
        onPauseOrDispose {}
    }
    if (!show) return
    fun done() {
        prefs(context).edit().putBoolean(DONE, true).apply()
        show = false
    }
    Row(
        Modifier
            .fillMaxWidth()
            .padding(start = 12.dp, end = 12.dp, bottom = 10.dp)
            .clip(MaterialTheme.shapes.large)
            .background(LocalHanami.current.panel)
            .padding(start = 16.dp, top = 8.dp, end = 8.dp, bottom = 8.dp),
        horizontalArrangement = Arrangement.spacedBy(8.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Text(
            "Keep downloads going in the background",
            Modifier.weight(1f),
            style = MaterialTheme.typography.bodyMedium,
        )
        SoftButton("Allow", {
            done()
            askForExemption(context)
        })
        RoundButton(Icons.Close, "Dismiss", ::done)
    }
}
