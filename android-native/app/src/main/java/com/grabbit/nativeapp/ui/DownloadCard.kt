package com.grabbit.nativeapp.ui

import androidx.compose.animation.core.Animatable
import androidx.compose.animation.core.LinearEasing
import androidx.compose.animation.core.tween
import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.combinedClickable
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.Immutable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.snapshotFlow
import androidx.compose.runtime.snapshots.Snapshot
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.drawBehind
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.selected
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import com.grabbit.nativeapp.engine.Download
import com.grabbit.nativeapp.engine.Kind
import com.grabbit.nativeapp.engine.State
import kotlinx.coroutines.flow.collectLatest

/**
 * The parts of a download that rarely change. The card is composed from this, so a tick of
 * progress or speed does not compose it again.
 */
@Immutable
data class CardFace(
    val id: String,
    val name: String,
    val kind: Kind,
    val state: State,
    val finished: Boolean,
    val thumbnail: String,
)

fun Download.face() = CardFace(id, name, kind, state, finished, thumbnail)

@Immutable
class CardActions(
    val tap: (String) -> Unit,
    val longPress: (String) -> Unit,
    val toggle: (String) -> Unit,
    val share: (String) -> Unit,
    val remove: (String) -> Unit,
)

/** detail and progress are lambdas so that each is read only by what draws it. */
@OptIn(ExperimentalFoundationApi::class)
@Composable
fun DownloadCard(
    face: CardFace,
    selecting: Boolean,
    selected: Boolean,
    detail: () -> String,
    progress: () -> Float,
    actions: CardActions,
    modifier: Modifier = Modifier,
) {
    val scheme = MaterialTheme.colorScheme
    val shape = MaterialTheme.shapes.medium
    val tint = stateColor(face.state)
    Column(
        modifier
            .fillMaxWidth()
            .clip(shape)
            .background(if (selected) scheme.secondaryContainer else scheme.surfaceContainer)
            .border(1.dp, LocalHanami.current.panelEdge, shape)
            // combinedClickable gives the long-press haptic itself.
            .combinedClickable(
                onClick = { actions.tap(face.id) },
                onLongClick = { actions.longPress(face.id) },
            )
            .testTag("card:${face.id}")
            .semantics { this.selected = selected }
            .padding(start = 12.dp, top = 8.dp, end = 4.dp, bottom = 10.dp),
    ) {
        Row(Modifier.height(52.dp), verticalAlignment = Alignment.CenterVertically) {
            if (selecting) Tick(selected) else Thumbnail(face, tint)
            Spacer(Modifier.width(12.dp))
            Text(
                face.name,
                Modifier.weight(1f).padding(end = 4.dp),
                style = MaterialTheme.typography.bodyLarge,
                maxLines = 2,
                overflow = TextOverflow.Ellipsis,
            )
            if (!selecting) {
                if (face.state != State.COMPLETED) {
                    val (icon, words) = when (face.state) {
                        State.PAUSED -> Icons.Play to "Resume"
                        State.ERROR -> Icons.Retry to "Retry"
                        else -> Icons.Pause to "Pause"
                    }
                    IconButton(onClick = { actions.toggle(face.id) }) {
                        Icon(icon, contentDescription = words)
                    }
                }
                if (face.finished) {
                    IconButton(onClick = { actions.share(face.id) }) {
                        Icon(Icons.Share, contentDescription = "Share")
                    }
                }
                IconButton(onClick = { actions.remove(face.id) }) {
                    Icon(Icons.Close, contentDescription = "Remove")
                }
            }
        }
        ProgressLine(progress, tint, scheme.secondaryContainer, Modifier.padding(top = 4.dp, end = 8.dp))
        DetailText(
            detail,
            // Why something failed is worth reading in full.
            lines = if (face.state == State.ERROR) 4 else 1,
            color = when (face.state) {
                State.ERROR, State.COMPLETED, State.SEEDING -> tint
                else -> scheme.onSurfaceVariant
            },
        )
    }
}

/** Its own composable: a new speed composes this one line and nothing else. */
@Composable
private fun DetailText(detail: () -> String, lines: Int, color: Color) {
    Text(
        detail(),
        Modifier.padding(top = 6.dp, end = 8.dp),
        color = color,
        style = MaterialTheme.typography.bodySmall,
        maxLines = lines,
        overflow = TextOverflow.Ellipsis,
    )
}

/** Glides to each new figure, and only redraws while it does: no composition, no layout. */
@Composable
private fun ProgressLine(progress: () -> Float, color: Color, track: Color, modifier: Modifier) {
    val latest = rememberUpdatedState(progress)
    val shown = remember { Animatable(Snapshot.withoutReadObservation { progress() }.coerceIn(0f, 1f)) }
    LaunchedEffect(Unit) {
        snapshotFlow { latest.value().coerceIn(0f, 1f) }.collectLatest { target ->
            // Going backwards means it started over: no sliding back.
            if (target < shown.value) shown.snapTo(target)
            else shown.animateTo(target, tween(durationMillis = 300, easing = LinearEasing))
        }
    }
    Box(
        modifier
            .fillMaxWidth()
            .height(4.dp)
            .drawBehind {
                val fraction = shown.value
                val height = size.height
                val round = CornerRadius(height / 2)
                val done = if (fraction > 0f) maxOf(height, size.width * fraction) else 0f
                if (done > 0f) drawRoundRect(color, size = Size(done, height), cornerRadius = round)
                val start = if (done > 0f) done + 4.dp.toPx() else 0f
                if (size.width > start) {
                    drawRoundRect(track, Offset(start, 0f), Size(size.width - start, height), round)
                }
                if (fraction < 1f) {
                    drawCircle(color, height / 2, Offset(size.width - height / 2, height / 2))
                }
            },
    )
}

@Composable
private fun Tick(on: Boolean) {
    val scheme = MaterialTheme.colorScheme
    Box(Modifier.size(48.dp), contentAlignment = Alignment.Center) {
        Box(
            Modifier
                .size(26.dp)
                .clip(CircleShape)
                .background(if (on) scheme.primary else Color.Transparent)
                .border(2.dp, if (on) scheme.primary else scheme.onSurfaceVariant, CircleShape),
            contentAlignment = Alignment.Center,
        ) {
            if (on) Icon(Icons.Check, contentDescription = null, Modifier.size(18.dp), tint = scheme.onPrimary)
        }
    }
}

fun glyphFor(kind: Kind) = when (kind) {
    Kind.VIDEO -> Icons.Video
    Kind.PHOTO -> Icons.Photo
    Kind.TORRENT -> Icons.Torrent
    Kind.FILE -> Icons.Document
}

@Composable
private fun Thumbnail(face: CardFace, tint: Color) {
    Box(
        Modifier
            .size(48.dp)
            .clip(MaterialTheme.shapes.small)
            .background(MaterialTheme.colorScheme.surfaceContainerHighest),
        contentAlignment = Alignment.Center,
    ) {
        val glyph = when {
            face.state == State.ERROR -> Icons.Error
            face.state == State.SEEDING && face.kind == Kind.TORRENT -> Icons.Seed
            else -> glyphFor(face.kind)
        }
        Icon(glyph, contentDescription = null, tint = tint)
        // Drawn over the glyph, which stays if the picture never comes.
        if (face.thumbnail.isNotEmpty() && face.state != State.ERROR) {
            RemoteImage(face.thumbnail, Modifier.size(48.dp))
        }
    }
}
