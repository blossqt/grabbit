package com.grabbit.nativeapp.ui

import android.graphics.BitmapFactory
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.stateDescription
import androidx.compose.ui.unit.dp
import java.util.Locale
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.withContext

private fun timestamp(seconds: Double): String {
    val ms = (seconds * 1000).toLong()
    if (ms >= 3_600_000) {
        return String.format(
            Locale.ROOT, "%d:%02d:%02d.%d", ms / 3_600_000, ms / 60000 % 60, ms / 1000 % 60, ms % 1000 / 100,
        )
    }
    return String.format(Locale.ROOT, "%d:%02d.%03d", ms / 60000, ms / 1000 % 60, ms % 1000)
}

@Composable
internal fun FramePicker(choices: ChoiceState) {
    val at = choices.frameAt
    val duration = choices.link.duration
    val end = (duration - 0.05).coerceAtLeast(0.0)
    var attempt by remember(choices) { mutableIntStateOf(0) }
    var frame by remember(choices) { mutableStateOf<ImageBitmap?>(null) }
    var failed by remember(choices) { mutableStateOf(false) }
    var loading by remember(choices) { mutableStateOf(true) }
    var shownAt by remember(choices) { mutableDoubleStateOf(0.0) } // the time of the picture on show

    // Ask once the finger rests. The old picture stays till the new one is here, and a late
    // response cannot replace the current frame.
    LaunchedEffect(choices, at, attempt) {
        loading = true
        delay(150)
        val next = try {
            val bytes = choices.engine?.preview(choices.link, at)
            withContext(Dispatchers.Default) {
                bytes?.let { BitmapFactory.decodeByteArray(it, 0, it.size)?.asImageBitmap() }
            }
        } catch (cancelled: CancellationException) {
            throw cancelled
        } catch (_: Exception) {
            null
        }
        if (next != null) {
            frame = next
            shownAt = at
        }
        failed = next == null
        loading = false
    }
    Column(Modifier.fillMaxWidth().padding(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Box(Modifier.fillMaxWidth().height(158.dp).clip(MaterialTheme.shapes.medium), contentAlignment = Alignment.Center) {
            frame?.let {
                Image(
                    it,
                    "Frame at ${timestamp(shownAt)}",
                    Modifier.fillMaxSize(),
                    alpha = if (loading || failed) 0.5f else 1f,
                )
            }
            if (loading && !failed) CircularProgressIndicator(Modifier.size(28.dp))
            if (failed) Column(
                // Its own ground, to be read over the old picture.
                Modifier
                    .clip(MaterialTheme.shapes.medium)
                    .background(MaterialTheme.colorScheme.surface.copy(alpha = 0.85f))
                    .padding(12.dp),
                horizontalAlignment = Alignment.CenterHorizontally,
            ) {
                Text("Could not load the preview.")
                SoftButton("Try again", {
                    failed = false
                    attempt++
                })
            }
        }
        Text("${timestamp(at)} / ${timestamp(duration)}", style = MaterialTheme.typography.bodyMedium)
        Slider(
            value = at.toFloat(),
            onValueChange = { choices.frameAt = it.toDouble().coerceIn(0.0, end) },
            valueRange = 0f..end.coerceAtLeast(0.001).toFloat(),
            enabled = end > 0,
            modifier = Modifier.testTag("frame-time").semantics {
                contentDescription = "Frame time"
                stateDescription = timestamp(at)
            },
        )
        Row(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
            for (format in listOf("png", "jpg")) {
                FilterChip(
                    selected = choices.frameFormat == format,
                    onClick = { choices.frameFormat = format },
                    label = { Text(format.uppercase(Locale.ROOT)) },
                    colors = FilterChipDefaults.filterChipColors(
                        containerColor = LocalHanami.current.soft,
                        selectedContainerColor = LocalHanami.current.accent,
                        selectedLabelColor = LocalHanami.current.onAccent,
                    ),
                    border = null,
                )
            }
        }
    }
}
