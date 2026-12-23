package com.grabbit.nativeapp.ui

import androidx.compose.foundation.layout.*
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalUriHandler
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import com.grabbit.nativeapp.BuildConfig
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URL

// The published Kivy APK has a different package. Only offer native trial builds,
// and let the user inspect the Actions page before downloading anything.
private const val REPO = "blossqt/grabbit"
private const val BRANCH = "claude/project-thread-3rdpe4"

internal fun newerTrial(json: String, installed: Int): Long? {
    val runs = JSONObject(json).getJSONArray("workflow_runs")
    if (runs.length() == 0) return null
    val run = runs.getJSONObject(0)
    if (run.getString("head_branch") != BRANCH || run.getString("conclusion") != "success") return null
    return run.getLong("id").takeIf { it > 0 && run.getInt("run_number") > installed }
}

private fun fetch(path: String): String {
    val url = URL("https://api.github.com/repos/$REPO/actions/$path")
    val connection = url.openConnection() as HttpURLConnection
    try {
        connection.connectTimeout = 6000
        connection.readTimeout = 8000
        connection.setRequestProperty("User-Agent", "Grabbit-Native")
        check(connection.responseCode == 200)
        return connection.inputStream.bufferedReader().use { it.readText() }
    } finally {
        connection.disconnect()
    }
}

internal fun availableApk(json: String): Boolean {
    val files = JSONObject(json).getJSONArray("artifacts")
    return (0 until files.length()).any { index ->
        val file = files.getJSONObject(index)
        file.optString("name") == "grabbit-native-arm64-v8a" && !file.optBoolean("expired", true)
    }
}

private suspend fun latestTrial(): Long? = withContext(Dispatchers.IO) {
    val json = fetch("workflows/android-native.yml/runs?branch=$BRANCH&status=success&per_page=1")
    newerTrial(json, BuildConfig.VERSION_CODE)?.takeIf { availableApk(fetch("runs/$it/artifacts")) }
}

@Composable
internal fun TrialUpdates() {
    val scope = rememberCoroutineScope()
    val browser = LocalUriHandler.current
    var busy by remember { mutableStateOf(false) }
    var message by remember { mutableStateOf("") }
    var run by remember { mutableStateOf<Long?>(null) }
    Column(Modifier.padding(18.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
        Text("New Grabbit ${BuildConfig.VERSION_NAME}", style = MaterialTheme.typography.titleMedium)
        var moving by remember { mutableStateOf("") }
        var compiled by remember { mutableStateOf<Boolean?>(null) }
        LaunchedEffect(Unit) {
            compiled = Smoothness.compiled()
            while (true) {
                moving = Smoothness.words()
                delay(2000)
            }
        }
        if (moving.isNotEmpty()) Text("Scrolling: $moving", style = MaterialTheme.typography.bodyMedium)
        if (compiled == false) {
            Text(
                "Android has not finished speeding this app up. It does that by itself while the phone " +
                    "is charging and not in use.",
                style = MaterialTheme.typography.bodyMedium,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
        if (message.isNotEmpty()) {
            Text(
                message,
                Modifier.semantics { liveRegion = LiveRegionMode.Polite },
                style = MaterialTheme.typography.bodyMedium,
            )
        }
        val available = run
        if (available != null) {
            SoftButton("View build on GitHub", {
                try {
                    browser.openUri("https://github.com/$REPO/actions/runs/$available")
                } catch (_: Exception) {
                    message = "Could not open GitHub. Check your browser and try again."
                }
            })
        } else {
            SoftButton(if (busy) "Checking…" else "Check for updates", {
                busy = true
                message = "" // so that the same answer is said again
                scope.launch {
                    try {
                        run = latestTrial()
                        message = if (run == null) "No newer native trial is available."
                            else "A newer native trial is available. Sign in to GitHub to download the ARM64 build."
                    } catch (cancelled: CancellationException) {
                        throw cancelled
                    } catch (_: Exception) {
                        message = "Could not check for updates. Check your connection and try again."
                    } finally {
                        busy = false
                    }
                }
            }, enabled = !busy)
        }
    }
}
