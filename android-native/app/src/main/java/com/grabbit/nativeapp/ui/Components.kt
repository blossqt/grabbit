package com.grabbit.nativeapp.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.defaultMinSize
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.selection.selectableGroup
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.minimumInteractiveComponentSize
import androidx.compose.runtime.Composable
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import coil3.compose.AsyncImage
import coil3.network.NetworkHeaders
import coil3.network.httpHeaders
import coil3.request.ImageRequest
import com.grabbit.nativeapp.engine.Option
import java.io.File

/** Hanami's main button: the pink, blush at the top. */
@Composable
fun PinkButton(text: String, onClick: () -> Unit, modifier: Modifier = Modifier, enabled: Boolean = true) {
    val colors = LocalHanami.current
    FaceButton(text, onClick, colors.pinkFace, colors.edge, colors.onAccent, modifier, enabled)
}

/** Hanami's plain button: a pane with a ring round it. */
@Composable
fun PaneButton(text: String, onClick: () -> Unit, modifier: Modifier = Modifier, enabled: Boolean = true) {
    val colors = LocalHanami.current
    FaceButton(
        text, onClick, colors.buttonFace, colors.buttonRing,
        MaterialTheme.colorScheme.onSurface, modifier, enabled,
    )
}

@Composable
private fun FaceButton(
    text: String,
    onClick: () -> Unit,
    face: Brush,
    ring: Color,
    words: Color,
    modifier: Modifier,
    enabled: Boolean,
) {
    val shape = MaterialTheme.shapes.medium
    Box(
        modifier
            .alpha(if (enabled) 1f else 0.38f)
            .defaultMinSize(minHeight = 48.dp)
            .clip(shape)
            .background(face)
            .border(1.dp, ring, shape)
            .clickable(enabled = enabled, role = Role.Button, onClick = onClick)
            .padding(horizontal = 16.dp, vertical = 6.dp),
        contentAlignment = Alignment.Center,
    ) {
        Text(
            text,
            color = words,
            style = MaterialTheme.typography.labelLarge,
            fontWeight = FontWeight.Bold,
            textAlign = TextAlign.Center,
            maxLines = 2,
            overflow = TextOverflow.Ellipsis,
        )
    }
}

/** A choice chip: the suite's pink and a tick once on. */
@Composable
fun HanamiChip(label: String, selected: Boolean, onClick: () -> Unit, modifier: Modifier = Modifier) {
    val colors = LocalHanami.current
    val scheme = MaterialTheme.colorScheme
    val shape = MaterialTheme.shapes.small
    val words = if (selected) colors.onAccent else scheme.onSurfaceVariant
    Row(
        modifier
            .minimumInteractiveComponentSize()
            .height(34.dp)
            .clip(shape)
            .background(if (selected) colors.accent else scheme.surfaceContainer)
            .border(1.dp, if (selected) colors.edge else colors.panelEdge, shape)
            .selectable(selected = selected, role = Role.RadioButton, onClick = onClick)
            .padding(horizontal = 14.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(6.dp),
    ) {
        if (selected) Icon(Icons.Check, contentDescription = null, Modifier.size(16.dp), tint = words)
        Text(label, color = words, style = MaterialTheme.typography.labelLarge, maxLines = 1)
    }
}

/** Hanami's segmented row: a sunk track with the chosen pane raised on it. */
@Composable
fun Segmented(options: List<Option>, selected: String, onSelect: (String) -> Unit, modifier: Modifier = Modifier) {
    val colors = LocalHanami.current
    Row(
        modifier
            .clip(MaterialTheme.shapes.medium)
            .background(colors.track)
            .padding(3.dp)
            .selectableGroup(),
    ) {
        options.forEach { option ->
            val on = option.key == selected
            Box(
                Modifier
                    .weight(1f)
                    .height(40.dp)
                    .clip(MaterialTheme.shapes.small)
                    .background(if (on) colors.thumb else Color.Transparent)
                    .selectable(selected = on, role = Role.RadioButton) { onSelect(option.key) },
                contentAlignment = Alignment.Center,
            ) {
                Text(
                    option.label,
                    style = MaterialTheme.typography.labelLarge,
                    color = if (on) MaterialTheme.colorScheme.onSurface
                    else MaterialTheme.colorScheme.onSurfaceVariant,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                )
            }
        }
    }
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
    AsyncImage(model = request, contentDescription = null, modifier = modifier, contentScale = contentScale)
}
