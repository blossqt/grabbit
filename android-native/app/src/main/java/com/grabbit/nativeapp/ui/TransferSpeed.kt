package com.grabbit.nativeapp.ui

import android.os.SystemClock
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.ui.Alignment
import androidx.compose.ui.draw.rotate
import androidx.compose.material3.Text
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.unit.dp
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.LocalLifecycleOwner
import androidx.lifecycle.repeatOnLifecycle
import com.grabbit.nativeapp.engine.Link
import kotlinx.coroutines.delay

private const val MINUTE = 60_000L
private const val GAP = 2_500L // further apart than this, two samples are not joined

/** The last minute's speeds. Outside the composition, so leaving the tab loses nothing. */
private object SpeedHistory {
    class Sample(val at: Long, val down: Long, val up: Long)

    val samples = mutableStateListOf<Sample>()

    fun add(down: Long, up: Long) {
        val now = SystemClock.elapsedRealtime()
        if (samples.lastOrNull()?.let { now - it.at < 500 } == true) return
        while (samples.isNotEmpty() && now - samples.first().at > MINUTE) samples.removeAt(0)
        samples.add(Sample(now, down, up))
    }
}

/** Samples while the Downloading tab is up; what was not watched stays a gap. */
@Composable
internal fun SampleSpeeds(shelf: Shelf) {
    val owner = LocalLifecycleOwner.current
    LaunchedEffect(owner, shelf) {
        owner.lifecycle.repeatOnLifecycle(Lifecycle.State.RESUMED) {
            while (true) {
                val now = shelf.now
                if (now.link == Link.READY) SpeedHistory.add(now.downSpeed, now.upSpeed)
                delay(1000)
            }
        }
    }
}

@Composable
internal fun TransferSpeed(shelf: Shelf) {
    var expanded by rememberSaveable { mutableStateOf(false) }
    val rates by remember(shelf) { derivedStateOf { shelf.now.downSpeed to shelf.now.upSpeed } }
    val ink = MaterialTheme.colorScheme.onSurfaceVariant
    val down = if (LocalHanami.current.dark) LocalHanami.current.accent else MaterialTheme.colorScheme.primary
    fun rate(n: Long) = humanSpeed(n).ifEmpty { "0 B/s" }
    Row(
        Modifier.testTag("transfer-speed").clickable(
            role = Role.Button,
            onClickLabel = if (expanded) "Hide speed graph" else "Show speed graph",
        ) { expanded = !expanded }.defaultMinSize(minHeight = 48.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Text(
            "↓ ${rate(rates.first)}    ↑ ${rate(rates.second)}",
            Modifier.clearAndSetSemantics {
                contentDescription = "Download ${rate(rates.first)}, upload ${rate(rates.second)}"
            },
            color = ink,
            style = MaterialTheme.typography.bodyMedium,
        )
        Icon(Icons.Forward, null, Modifier.padding(start = 8.dp).size(16.dp)
            .rotate(if (expanded) -90f else 90f), tint = ink)
    }
    if (!expanded) return
    val grid = LocalHanami.current.track
    Canvas(Modifier.fillMaxWidth().height(76.dp).testTag("speed-graph").padding(vertical = 6.dp)) {
        val now = SystemClock.elapsedRealtime()
        val samples = SpeedHistory.samples.filter { now - it.at <= MINUTE }
        val peak = samples.maxOfOrNull { maxOf(it.down, it.up) }?.coerceAtLeast(1L) ?: 1L
        for (i in 0..2) {
            val y = size.height * i / 2
            drawLine(grid, Offset(0f, y), Offset(size.width, y), 1.dp.toPx())
        }
        for (upload in listOf(true, false)) {
            val path = Path()
            val color = if (upload) ink else down
            samples.forEachIndexed { i, sample ->
                val x = size.width * (1f - (now - sample.at) / MINUTE.toFloat())
                val y = size.height * (1f - (if (upload) sample.up else sample.down).toFloat() / peak)
                val joined = i > 0 && sample.at - samples[i - 1].at <= GAP
                if (joined) path.lineTo(x, y) else path.moveTo(x, y)
                // A dot on the newest, and on one with a gap on both sides.
                val alone = !joined && i < samples.lastIndex && samples[i + 1].at - sample.at > GAP
                if (alone || i == samples.lastIndex) drawCircle(color, 2.dp.toPx(), Offset(x, y))
            }
            drawPath(path, color, style = Stroke(2.dp.toPx()))
        }
    }
    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
        Text("↓ Download", style = MaterialTheme.typography.labelSmall, color = down)
        Text("↑ Upload", style = MaterialTheme.typography.labelSmall, color = ink)
        Text("Last minute", style = MaterialTheme.typography.labelSmall, color = ink)
    }
}
