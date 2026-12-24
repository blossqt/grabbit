package com.grabbit.nativeapp.ui

import androidx.compose.animation.core.Animatable
import androidx.compose.animation.core.LinearEasing
import androidx.compose.animation.core.tween
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.defaultMinSize
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.minimumInteractiveComponentSize
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.setValue
import androidx.compose.runtime.snapshotFlow
import androidx.compose.runtime.snapshots.Snapshot
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import coil3.compose.AsyncImage
import coil3.network.NetworkHeaders
import coil3.network.httpHeaders
import coil3.request.ImageRequest
import com.grabbit.nativeapp.engine.Kind
import com.grabbit.nativeapp.engine.State
import java.io.File
import kotlinx.coroutines.flow.collectLatest

/** The one main button of a page: a pink pill. */
@Composable
fun PinkButton(text: String, onClick: () -> Unit, modifier: Modifier = Modifier, enabled: Boolean = true) {
    val colors = LocalHanami.current
    PillButton(text, onClick, colors.accent, colors.onAccent, modifier, enabled)
}

/** Any other button: a grey pill. */
@Composable
fun SoftButton(text: String, onClick: () -> Unit, modifier: Modifier = Modifier, enabled: Boolean = true) {
    PillButton(text, onClick, LocalHanami.current.soft, MaterialTheme.colorScheme.onSurface, modifier, enabled)
}

@Composable
private fun PillButton(
    text: String,
    onClick: () -> Unit,
    face: Color,
    words: Color,
    modifier: Modifier,
    enabled: Boolean,
) {
    Box(
        modifier
            .alpha(if (enabled) 1f else 0.38f)
            .defaultMinSize(minHeight = 54.dp)
            .clip(CircleShape)
            .background(face)
            .clickable(enabled = enabled, role = Role.Button, onClick = onClick)
            .padding(horizontal = 20.dp, vertical = 8.dp),
        contentAlignment = Alignment.Center,
    ) {
        Text(
            text,
            color = words,
            style = MaterialTheme.typography.titleMedium,
            fontWeight = FontWeight.SemiBold,
            textAlign = TextAlign.Center,
            maxLines = 2,
            overflow = TextOverflow.Ellipsis,
        )
    }
}

/** A round grey button with an icon. description is what it does, for people who cannot see it. */
@Composable
fun RoundButton(
    icon: ImageVector,
    description: String,
    onClick: () -> Unit,
    modifier: Modifier = Modifier,
) {
    Box(
        modifier
            .minimumInteractiveComponentSize()
            .size(44.dp)
            .clip(CircleShape)
            .background(LocalHanami.current.soft)
            .clickable(role = Role.Button, onClick = onClick),
        contentAlignment = Alignment.Center,
    ) { Icon(icon, contentDescription = description, Modifier.size(20.dp)) }
}

/** The heading over a group: "Today", "Paused". */
@Composable
fun GroupTitle(text: String, modifier: Modifier = Modifier) {
    Text(
        text,
        modifier.semantics { heading() },
        style = MaterialTheme.typography.titleMedium,
        fontWeight = FontWeight.SemiBold,
    )
}

/** The tick on something being selected: empty until it is on. For lying on a picture. */
@Composable
fun Tick(on: Boolean, modifier: Modifier = Modifier) {
    val scheme = MaterialTheme.colorScheme
    Box(
        modifier
            .size(24.dp)
            .clip(CircleShape)
            .background(if (on) scheme.primary else Color.Black.copy(alpha = 0.35f))
            .border(1.5.dp, if (on) scheme.primary else Color.White, CircleShape),
        contentAlignment = Alignment.Center,
    ) {
        if (on) Icon(Icons.Check, contentDescription = null, Modifier.size(16.dp), tint = scheme.onPrimary)
    }
}

fun glyphFor(kind: Kind) = when (kind) {
    Kind.VIDEO -> Icons.Video
    Kind.PHOTO -> Icons.Photo
    Kind.TORRENT -> Icons.Torrent
    Kind.FILE -> Icons.Document
}

/** A download's picture, or the sign of its kind. Its size and shape come from the modifier. */
@Composable
fun Picture(face: CardFace, modifier: Modifier = Modifier, glyphSize: Dp = 28.dp) {
    Box(modifier.background(LocalHanami.current.soft), contentAlignment = Alignment.Center) {
        val failed = face.state == State.ERROR
        val hasPicture = face.thumbnail.isNotEmpty() && !failed
        var broken by remember(face.thumbnail) { mutableStateOf(false) }
        // Not drawn behind a picture that is coming: in a grid that is a hidden drawing a cell.
        if (!hasPicture || broken) {
            Icon(
                if (failed) Icons.Error else glyphFor(face.kind),
                contentDescription = null,
                Modifier.size(glyphSize),
                tint = if (failed) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
        if (hasPicture) RemoteImage(face.thumbnail, Modifier.fillMaxSize(), onBroken = { broken = true })
    }
}

/**
 * The progress shown, gliding to each new figure. Read it only while drawing: then a new figure
 * redraws one bar or ring, and composes nothing.
 */
@Composable
fun glide(progress: () -> Float): () -> Float {
    val latest = rememberUpdatedState(progress)
    val shown = remember { Animatable(Snapshot.withoutReadObservation { progress() }.coerceIn(0f, 1f)) }
    LaunchedEffect(Unit) {
        snapshotFlow { latest.value().coerceIn(0f, 1f) }.collectLatest { target ->
            // Going backwards means it started over: no sliding back.
            if (target < shown.value) shown.snapTo(target)
            else shown.animateTo(target, tween(durationMillis = 300, easing = LinearEasing))
        }
    }
    return remember { { shown.value } }
}

// Some sites turn away anything that is not a browser asking for a picture.
private const val BrowserAgent = "Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 " +
    "(KHTML, like Gecko) Chrome/141.0.0.0 Mobile Safari/537.36"

/** A picture from the web or a file, decoded at the size of its slot (Coil does that itself). */
@Composable
fun RemoteImage(
    url: String,
    modifier: Modifier = Modifier,
    headers: Map<String, String> = emptyMap(),
    contentScale: ContentScale = ContentScale.Crop,
    onBroken: () -> Unit = {},
) {
    val context = LocalContext.current
    val request = remember(url, headers) {
        val sent = NetworkHeaders.Builder()
        sent["User-Agent"] = BrowserAgent
        headers.forEach { (key, value) -> sent[key] = value }
        ImageRequest.Builder(context)
            .data(if (url.startsWith("/")) File(url) else url)
            .httpHeaders(sent.build())
            .build()
    }
    AsyncImage(
        model = request,
        contentDescription = null,
        modifier = modifier,
        onError = { onBroken() },
        contentScale = contentScale,
    )
}
