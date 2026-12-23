package com.grabbit.nativeapp.ui

import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawing
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.windowInsetsPadding
import androidx.compose.foundation.lazy.grid.GridCells
import androidx.compose.foundation.lazy.grid.GridItemSpan
import androidx.compose.foundation.lazy.grid.LazyVerticalGrid
import androidx.compose.foundation.lazy.grid.itemsIndexed
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.selection.toggleable
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.derivedStateOf
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.hapticfeedback.HapticFeedbackType
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.LocalHapticFeedback
import androidx.compose.ui.platform.LocalWindowInfo
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.grabbit.nativeapp.engine.Choice
import com.grabbit.nativeapp.engine.Kind
import com.grabbit.nativeapp.engine.Piece
import com.grabbit.nativeapp.engine.ReadLink

/** The full page for one link: opens at once, and fills in when the link has been read. */
@Composable
fun LinkScreen(
    state: LinkState,
    onClose: () -> Unit,
    onRetry: () -> Unit,
    onDownload: (Choice) -> Unit,
    modifier: Modifier = Modifier,
) {
    Surface(modifier.fillMaxSize(), color = MaterialTheme.colorScheme.surface) {
        Column(Modifier.windowInsetsPadding(WindowInsets.safeDrawing)) {
            Row(
                Modifier.height(64.dp).padding(horizontal = 4.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                IconButton(onClick = onClose) { Icon(Icons.Back, contentDescription = "Back") }
                Text(
                    "Download",
                    Modifier.padding(start = 8.dp),
                    style = TextStyle(fontFamily = TitleFont, fontSize = 26.sp),
                )
            }
            val body = Modifier.weight(1f).fillMaxWidth()
            when (state) {
                is LinkState.Reading -> Reading(state.url, body)
                is LinkState.Read ->
                    if (state.choices.link.failed) {
                        Failed(state.choices.link.title, state.choices.link.about, body)
                    } else {
                        Offer(state.choices, body)
                    }
                is LinkState.Broken -> Failed(state.url, state.error, body)
                LinkState.Closed -> Box(body)
            }
            Buttons(state, onClose, onRetry, onDownload)
        }
    }
}

@Composable
private fun Buttons(state: LinkState, onClose: () -> Unit, onRetry: () -> Unit, onDownload: (Choice) -> Unit) {
    val read = (state as? LinkState.Read)?.choices
    val failed = state is LinkState.Broken || read?.link?.failed == true
    val ready by remember(read) { derivedStateOf { read?.canDownload == true } }
    Row(
        Modifier.fillMaxWidth().padding(horizontal = 18.dp, vertical = 12.dp),
        horizontalArrangement = Arrangement.spacedBy(10.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        PaneButton("Cancel", onClose, Modifier.weight(1f))
        when {
            failed && read?.link?.canSaveAsFile == true -> {
                PaneButton("Retry", onRetry, Modifier.weight(1f))
                PinkButton("Save as a file", { onDownload(Choice(asFile = true)) }, Modifier.weight(1.4f))
            }
            // A file that could not be copied has no address to read again.
            (state as? LinkState.Broken)?.url?.isEmpty() == true -> Unit
            failed -> PinkButton("Retry", onRetry, Modifier.weight(1f))
            else -> PinkButton(
                "Download",
                { read?.let { onDownload(it.choice()) } },
                Modifier.weight(1f).testTag("confirm"),
                enabled = ready,
            )
        }
    }
}

/** 16:9 across the page, but never so tall that a phone on its side shows nothing else. */
@Composable
private fun pictureShape(): Modifier {
    val tallest = with(LocalDensity.current) { (LocalWindowInfo.current.containerSize.height * 0.4f).toDp() }
    return Modifier.heightIn(max = tallest).aspectRatio(16f / 9f)
}

/** A quiet stand-in where the picture will be. */
@Composable
private fun Reading(url: String, modifier: Modifier) {
    val breathe = rememberInfiniteTransition(label = "reading")
    val glow = breathe.animateFloat(
        initialValue = 0.55f,
        targetValue = 1f,
        animationSpec = infiniteRepeatable(tween(900), RepeatMode.Reverse),
        label = "glow",
    )
    Column(
        modifier.verticalScroll(rememberScrollState()).padding(horizontal = 18.dp),
        verticalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        Box(
            pictureShape()
                .align(Alignment.CenterHorizontally)
                // Read in the layer, so the pulse never composes anything.
                .graphicsLayer { alpha = glow.value }
                .clip(MaterialTheme.shapes.large)
                .background(MaterialTheme.colorScheme.surfaceContainerHighest),
            contentAlignment = Alignment.Center,
        ) { CircularProgressIndicator(Modifier.size(32.dp)) }
        Text("Reading the link…", style = MaterialTheme.typography.titleMedium)
        if (url.isNotEmpty()) Text(
            url,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
            style = MaterialTheme.typography.bodyMedium,
            maxLines = 2,
            overflow = TextOverflow.Ellipsis,
        )
    }
}

@Composable
private fun Failed(title: String, error: String, modifier: Modifier) {
    Column(
        modifier.verticalScroll(rememberScrollState()).padding(horizontal = 18.dp, vertical = 8.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        Icon(
            Icons.Error,
            contentDescription = null,
            Modifier.size(40.dp),
            tint = MaterialTheme.colorScheme.error,
        )
        Text(title, style = MaterialTheme.typography.titleMedium, maxLines = 3, overflow = TextOverflow.Ellipsis)
        Text(
            error.ifEmpty { "That link could not be read" },
            color = MaterialTheme.colorScheme.error,
            style = MaterialTheme.typography.bodyMedium,
        )
    }
}

/** Picture, words and choices, then a post's grid - one scrolling surface, never nested. */
@Composable
private fun Offer(choices: ChoiceState, modifier: Modifier) {
    val link = choices.link
    val grid = link.pieces.size > 1
    LazyVerticalGrid(
        columns = GridCells.Fixed(3),
        modifier = modifier,
        contentPadding = PaddingValues(horizontal = 18.dp, vertical = 4.dp),
        horizontalArrangement = Arrangement.spacedBy(6.dp),
        verticalArrangement = Arrangement.spacedBy(6.dp),
    ) {
        item(key = "head", span = { GridItemSpan(maxLineSpan) }, contentType = "head") {
            Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                if (!grid) Preview(link, Modifier.align(Alignment.CenterHorizontally))
                Text(
                    link.title,
                    style = MaterialTheme.typography.titleMedium,
                    maxLines = 2,
                    overflow = TextOverflow.Ellipsis,
                )
                if (link.about.isNotEmpty()) Quiet(link.about)
                if (link.types.isNotEmpty()) Choices(choices)
                if (grid) TickRow(choices)
            }
        }
        if (grid) {
            itemsIndexed(link.pieces, key = { _, it -> it.place }, contentType = { _, _ -> "piece" }) { index, piece ->
                Tile(piece, index + 1, choices)
            }
        }
    }
}

@Composable
private fun Preview(link: ReadLink, modifier: Modifier) {
    val shape = MaterialTheme.shapes.large
    Box(
        modifier
            .then(pictureShape())
            .clip(shape)
            .background(MaterialTheme.colorScheme.surfaceContainer)
            .border(1.dp, LocalHanami.current.panelEdge, shape),
        contentAlignment = Alignment.Center,
    ) {
        Icon(
            glyphFor(link.pieces.firstOrNull()?.kind ?: if (link.types.isEmpty()) Kind.FILE else Kind.VIDEO),
            contentDescription = null,
            Modifier.size(48.dp),
            tint = MaterialTheme.colorScheme.onSurfaceVariant,
        )
        link.picture?.let {
            RemoteImage(it.url, Modifier.fillMaxSize(), it.headers, ContentScale.Fit)
        }
    }
}

@Composable
private fun Heading(text: String) {
    Text(
        text,
        Modifier.padding(top = 4.dp),
        color = MaterialTheme.colorScheme.onSurfaceVariant,
        style = MaterialTheme.typography.titleSmall,
    )
}

@Composable
private fun Quiet(text: String) {
    Text(
        text,
        color = MaterialTheme.colorScheme.onSurfaceVariant,
        style = MaterialTheme.typography.bodyMedium,
    )
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun Choices(choices: ChoiceState) {
    val link = choices.link
    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Heading("Save as")
        Segmented(link.types, choices.type, { choices.type = it }, Modifier.fillMaxWidth())
        when (choices.type) {
            "video" -> {
                if (link.qualities.isNotEmpty()) {
                    Heading("Quality")
                    FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        link.qualities.forEach {
                            HanamiChip(it.label, choices.quality == it.key, { choices.quality = it.key })
                        }
                    }
                }
                if (link.containers.isNotEmpty()) {
                    Heading("File type")
                    Segmented(link.containers, choices.container, { choices.container = it }, Modifier.fillMaxWidth())
                }
            }
            "audio" -> {
                if (link.audio.isNotEmpty()) {
                    Heading("File type")
                    FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        link.audio.forEach {
                            HanamiChip(it.label, choices.audio == it.key, { choices.audio = it.key })
                        }
                    }
                }
                link.audioNotes[choices.audio]?.let { Quiet(it) }
            }
            "gif" -> {
                if (link.gifNote.isNotEmpty()) Quiet(link.gifNote)
            }
            else -> Unit
        }
    }
}

@Composable
private fun TickRow(choices: ChoiceState) {
    val total = choices.link.pieces.size
    val ticked = choices.ticked.size
    Row(verticalAlignment = Alignment.CenterVertically) {
        Text("$ticked of $total selected", Modifier.weight(1f), style = MaterialTheme.typography.bodyMedium)
        TextButton(onClick = {
            choices.ticked =
                if (choices.ticked.size == total) emptySet() else choices.link.pieces.map { it.place }.toSet()
        }) { Text(if (ticked == total) "Deselect" else "Select all") }
    }
}

@Composable
private fun Tile(piece: Piece, number: Int, choices: ChoiceState) {
    // Derived, so ticking one tile composes that tile only.
    val on by remember(piece, choices) { derivedStateOf { piece.place in choices.ticked } }
    val haptics = LocalHapticFeedback.current
    val scheme = MaterialTheme.colorScheme
    val shape = MaterialTheme.shapes.small
    val length = remember(piece) { if (piece.kind == Kind.PHOTO) "" else humanDuration(piece.seconds) }
    val spoken = when (piece.kind) {
        Kind.PHOTO -> "Photo $number"
        Kind.VIDEO -> if (length.isEmpty()) "Video $number" else "Video $number, $length"
        else -> "File $number"
    }
    Box(
        Modifier
            .aspectRatio(1f)
            .clip(shape)
            .background(scheme.surfaceContainerHighest)
            .border(2.dp, if (on) scheme.primary else Color.Transparent, shape)
            .toggleable(value = on, role = Role.Checkbox) { wanted ->
                haptics.performHapticFeedback(HapticFeedbackType.TextHandleMove)
                choices.ticked = if (wanted) choices.ticked + piece.place else choices.ticked - piece.place
            }
            .testTag("piece:${piece.place}")
            .semantics { contentDescription = spoken },
        contentAlignment = Alignment.Center,
    ) {
        Icon(glyphFor(piece.kind), contentDescription = null, tint = scheme.onSurfaceVariant)
        piece.picture?.let { RemoteImage(it.url, Modifier.fillMaxSize(), it.headers) }
        if (!on) Box(Modifier.fillMaxSize().background(Color.Black.copy(alpha = 0.45f)))
        Box(
            Modifier
                .align(Alignment.TopEnd)
                .padding(6.dp)
                .size(22.dp)
                .clip(CircleShape)
                .background(if (on) scheme.primary else Color.Black.copy(alpha = 0.35f))
                .border(1.5.dp, if (on) scheme.primary else Color.White, CircleShape),
            contentAlignment = Alignment.Center,
        ) {
            if (on) Icon(Icons.Check, contentDescription = null, Modifier.size(16.dp), tint = scheme.onPrimary)
        }
        if (length.isNotEmpty()) {
            Text(
                length,
                Modifier
                    .clearAndSetSemantics {} // already in the tile's description
                    .align(Alignment.BottomStart)
                    .padding(6.dp)
                    .clip(CircleShape)
                    .background(Color.Black.copy(alpha = 0.6f))
                    .padding(horizontal = 7.dp, vertical = 2.dp),
                color = Color.White,
                style = MaterialTheme.typography.labelSmall,
            )
        }
    }
}
