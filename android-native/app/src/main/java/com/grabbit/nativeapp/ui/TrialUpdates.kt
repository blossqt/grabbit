package com.grabbit.nativeapp.ui

import androidx.compose.foundation.layout.*
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalUriHandler
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import com.grabbit.nativeapp.BuildConfig
import com.grabbit.nativeapp.R
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.json.JSONArray
import java.net.HttpURLConnection
import java.net.URL

// Its releases are marked as early versions, with tags of their own: the repository's latest
// release is the other Grabbit.
private const val REPO = "blossqt/grabbit"
private const val TAG = "native-v0.1."

internal class Release(val number: Int, val page: String)

/** The newest release later than the installed one, from GitHub's list. */
internal fun newerRelease(json: String, installed: Int): Release? {
    val list = JSONArray(json)
    return (0 until list.length()).map { list.getJSONObject(it) }.mapNotNull { one ->
        val tag = one.optString("tag_name")
        val number = tag.removePrefix(TAG).toIntOrNull()
        if (!tag.startsWith(TAG) || number == null || number <= installed || one.optBoolean("draft")) null
        else Release(number, "https://github.com/$REPO/releases/tag/$tag")
    }.maxByOrNull { it.number }
}

private fun fetch(path: String): String {
    val url = URL("https://api.github.com/repos/$REPO/$path")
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

private suspend fun latest(): Release? = withContext(Dispatchers.IO) {
    newerRelease(fetch("releases?per_page=50"), BuildConfig.VERSION_CODE)
}

@Composable
internal fun TrialUpdates() {
    val scope = rememberCoroutineScope()
    val browser = LocalUriHandler.current
    var busy by remember { mutableStateOf(false) }
    var message by remember { mutableStateOf("") }
    var found by remember { mutableStateOf<Release?>(null) }
    Column(Modifier.padding(18.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
        Text("${stringResource(R.string.app_name)} ${BuildConfig.VERSION_NAME}", style = MaterialTheme.typography.titleMedium)
        var moving by remember { mutableStateOf("") }
        LaunchedEffect(Unit) {
            while (true) {
                moving = Smoothness.words()
                delay(2000)
            }
        }
        if (moving.isNotEmpty()) Text("Scrolling: $moving", style = MaterialTheme.typography.bodyMedium)
        if (message.isNotEmpty()) {
            Text(
                message,
                Modifier.semantics { liveRegion = LiveRegionMode.Polite },
                style = MaterialTheme.typography.bodyMedium,
            )
        }
        val available = found
        if (available != null) {
            SoftButton("Get it from GitHub", {
                try {
                    browser.openUri(available.page)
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
                        val newer = latest()
                        found = newer
                        message = if (newer == null) "This is the newest version."
                            else "Version 0.1.${newer.number} is out."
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
