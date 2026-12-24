package com.grabbit.nativeapp.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.*
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalUriHandler
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import com.grabbit.nativeapp.BuildConfig
import com.grabbit.nativeapp.R
import com.grabbit.nativeapp.engine.Prepare
import com.grabbit.nativeapp.engine.Release
import com.grabbit.nativeapp.engine.UpdateState
import com.grabbit.nativeapp.engine.Updates
import com.grabbit.nativeapp.engine.release
import kotlinx.coroutines.delay

@Composable
internal fun TrialUpdates() {
    val browser = LocalUriHandler.current
    val context = LocalContext.current
    val state by Updates.state.collectAsState()
    var blocked by remember { mutableStateOf("") }
    LaunchedEffect(Unit) { Updates.check(context, quiet = true) }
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
        val now = state
        val message = blocked.ifEmpty {
            when (now) {
                UpdateState.Idle, UpdateState.Checking -> ""
                UpdateState.UpToDate -> "This is the newest version."
                is UpdateState.Available -> "${now.note} Version ${now.release.version} is out.".trim()
                is UpdateState.Downloading -> "Version ${now.release.version} is out."
                is UpdateState.Asking -> "Android asks before it updates, and Grabbit closes while it does. " +
                    "If nothing asked, tap Install."
                is UpdateState.Failed -> now.message
            }
        }
        if (message.isNotEmpty()) {
            Text(
                message,
                Modifier.semantics { liveRegion = LiveRegionMode.Polite },
                style = MaterialTheme.typography.bodyMedium,
            )
        }
        val open: (String) -> Unit = { address ->
            try {
                browser.openUri(address)
            } catch (_: Exception) {
                blocked = "Could not open GitHub. Check your browser and try again."
            }
        }
        val install: (Release) -> Unit = { release ->
            blocked = ""
            try {
                val ask = Prepare.permission(context)
                if (ask != null) context.startActivity(ask) else Updates.update(context, release)
            } catch (_: RuntimeException) {
                blocked = "Android would not open the page that allows installing."
            }
        }
        when (now) {
            UpdateState.Idle, UpdateState.UpToDate, UpdateState.Checking -> {
                val busy = now == UpdateState.Checking
                SoftButton(if (busy) "Checking…" else "Check for updates", {
                    blocked = ""
                    Updates.check(context, quiet = false)
                }, enabled = !busy)
            }
            is UpdateState.Available -> SoftButton("Update", { install(now.release) })
            is UpdateState.Downloading -> {
                SoftButton("Downloading ${now.percent}%", {}, enabled = false)
                SoftButton("Cancel", { Updates.cancel() })
            }
            is UpdateState.Asking -> SoftButton("Install", { install(now.release) })
            is UpdateState.Failed -> {
                val release = now.release
                SoftButton("Try again", {
                    if (release == null) {
                        blocked = ""
                        Updates.check(context, quiet = false)
                    } else install(release)
                })
                if (release != null) SoftButton("Get it from GitHub", { open(release.page) })
            }
        }
    }
}

/** On the home page while there is a later version, until it is put off. */
@Composable
internal fun UpdateCard(onDismiss: () -> Unit) {
    val context = LocalContext.current
    val now by Updates.state.collectAsState()
    val release = now.release ?: return
    var blocked by remember { mutableStateOf(false) }
    Column(
        Modifier
            .fillMaxWidth()
            .padding(horizontal = 12.dp, vertical = 6.dp)
            .clip(MaterialTheme.shapes.large)
            .background(LocalHanami.current.panel)
            .padding(start = 16.dp, top = 14.dp, end = 8.dp, bottom = 4.dp),
    ) {
        GroupTitle("Version ${release.version} is out")
        val about = when (val state = now) {
            is UpdateState.Downloading -> "Downloading ${state.percent}%"
            is UpdateState.Asking -> "Android asks before it updates, and Grabbit closes while it does."
            is UpdateState.Failed -> state.message
            else -> if (blocked) "Android would not open the page that allows installing." else ""
        }
        if (about.isNotEmpty()) {
            Text(
                about,
                Modifier.padding(top = 4.dp, end = 8.dp),
                color = MaterialTheme.colorScheme.onSurfaceVariant,
                style = MaterialTheme.typography.bodyMedium,
            )
        }
        Row(Modifier.align(Alignment.End)) {
            if (now is UpdateState.Downloading) {
                TextButton(onClick = { Updates.cancel() }) { Text("Cancel") }
            } else {
                TextButton(onClick = onDismiss) { Text("Not now") }
                TextButton(onClick = {
                    blocked = false
                    try {
                        val ask = Prepare.permission(context)
                        if (ask != null) context.startActivity(ask) else Updates.update(context, release)
                    } catch (_: RuntimeException) {
                        blocked = true
                    }
                }) { Text("Update") }
            }
        }
    }
}
