package com.grabbit.nativeapp.ui

import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.defaultMinSize
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawing
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.layout.windowInsetsPadding
import androidx.compose.foundation.lazy.grid.GridCells
import androidx.compose.foundation.lazy.grid.GridItemSpan
import androidx.compose.foundation.lazy.grid.LazyVerticalGrid
import androidx.compose.foundation.lazy.grid.itemsIndexed
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.selection.selectableGroup
import androidx.compose.foundation.selection.toggleable
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.derivedStateOf
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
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
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.grabbit.nativeapp.engine.Choice
import com.grabbit.nativeapp.engine.Kind
import com.grabbit.nativeapp.engine.Option
import com.grabbit.nativeapp.engine.Piece
import com.grabbit.nativeapp.engine.ReadLink
import kotlinx.coroutines.launch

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
        Column(
            Modifier.windowInsetsPadding(WindowInsets.safeDrawing),
            horizontalAlignment = Alignment.CenterHorizontally,
        ) {
            TopBar(onClose)
            // On a phone on its side the page stays a column, not a stretched one.
            val body = Modifier.weight(1f).widthIn(max = PageWidth).fillMaxWidth()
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
            Buttons(state, onRetry, onDownload, Modifier.widthIn(max = PageWidth).fillMaxWidth())
        }
    }
}

private val PageWidth = 600.dp

@Composable
private fun TopBar(onClose: () -> Unit) {
    Box(
        Modifier.fillMaxWidth().defaultMinSize(minHeight = 64.dp).padding(horizontal = 8.dp),
        contentAlignment = Alignment.Center,
    ) {
        IconButton(onClick = onClose, Modifier.align(Alignment.CenterStart)) {
            Icon(Icons.Close, contentDescription = "Close")
        }
        Text(
            "New download",
            // Room for the X on both sides, so large words stay centred and clear of it.
            Modifier.padding(horizontal = 52.dp, vertical = 8.dp).semantics { heading() },
            fontSize = 17.sp,
            fontWeight = FontWeight.SemiBold,
            textAlign = TextAlign.Center,
        )
    }
}

@Composable
private fun Buttons(
    state: LinkState,
    onRetry: () -> Unit,
    onDownload: (Choice) -> Unit,
    modifier: Modifier,
) {
    val read = (state as? LinkState.Read)?.choices
    val failed = state is LinkState.Broken || read?.link?.failed == true
    val ready by remember(read) { derivedStateOf { read?.canDownload == true } }
    Column(
        modifier.padding(horizontal = 16.dp, vertical = 12.dp),
        verticalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        when {
            // A file that could not be copied has no address to read again.
            (state as? LinkState.Broken)?.url?.isEmpty() == true -> Unit
            failed -> {
                PinkButton("Try again", onRetry, Modifier.fillMaxWidth())
                if (read?.link?.canSaveAsFile == true) {
                    SoftButton("Save as a file", { onDownload(Choice(asFile = true)) }, Modifier.fillMaxWidth())
                }
            }
            else -> PinkButton(
                "Download",
                { read?.let { onDownload(it.choice()) } },
                Modifier.fillMaxWidth().testTag("confirm"),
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
        modifier.verticalScroll(rememberScrollState()).padding(horizontal = 16.dp),
        verticalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        Box(
            pictureShape()
                .align(Alignment.CenterHorizontally)
                // Read in the layer, so the pulse never composes anything.
                .graphicsLayer { alpha = glow.value }
                .clip(MaterialTheme.shapes.large)
                .background(LocalHanami.current.soft),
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
    Column(modifier.verticalScroll(rememberScrollState()).padding(horizontal = 16.dp, vertical = 8.dp)) {
        Column(
            Modifier
                .fillMaxWidth()
                .clip(MaterialTheme.shapes.large)
                .background(LocalHanami.current.panel)
                .padding(18.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            Icon(
                Icons.Error,
                contentDescription = null,
                Modifier.size(40.dp),
                tint = MaterialTheme.colorScheme.error,
            )
            Text(error.ifEmpty { "That link could not be read" }, style = MaterialTheme.typography.bodyLarge)
            if (title.isNotEmpty()) {
                Text(
                    title,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                    style = MaterialTheme.typography.bodyMedium,
                    maxLines = 3,
                    overflow = TextOverflow.Ellipsis,
                )
            }
        }
    }
}

/** Picture, words and choices, then a post's grid - one scrolling surface, never nested. */
@Composable
private fun Offer(choices: ChoiceState, modifier: Modifier) {
    val link = choices.link
    val grid = link.pieces.size > 1
    // Which row's list is open. Held here, so scrolling its row away does not shut it.
    var asking by rememberSaveable(link.id) { mutableStateOf("") }
    LazyVerticalGrid(
        columns = GridCells.Fixed(3),
        modifier = modifier,
        contentPadding = PaddingValues(horizontal = 16.dp, vertical = 4.dp),
        horizontalArrangement = Arrangement.spacedBy(6.dp),
        verticalArrangement = Arrangement.spacedBy(6.dp),
    ) {
        item(key = "head", span = { GridItemSpan(maxLineSpan) }, contentType = "head") {
            Column {
                if (!grid && choices.type != "image") Preview(link, Modifier.align(Alignment.CenterHorizontally))
                Text(
                    link.title,
                    Modifier.padding(start = 6.dp, top = 18.dp, end = 6.dp),
                    fontSize = 20.sp,
                    lineHeight = 26.sp,
                    fontWeight = FontWeight.SemiBold,
                    maxLines = 4,
                    overflow = TextOverflow.Ellipsis,
                )
                if (link.about.isNotEmpty()) {
                    Quiet(link.about, Modifier.padding(start = 6.dp, top = 5.dp, end = 6.dp))
                }
                if (link.types.isNotEmpty()) {
                    Kinds(choices, Modifier.padding(top = 22.dp))
                    Details(choices, onAsk = { asking = it })
                }
                if (grid) TickRow(choices)
            }
        }
        if (grid) {
            itemsIndexed(link.pieces, key = { _, it -> it.place }, contentType = { _, _ -> "piece" }) { index, piece ->
                Tile(piece, index + 1, choices)
            }
        }
    }

    val shut = { asking = "" }
    when (asking) {
        "quality" -> Options("Quality", link.qualities, choices.quality, { choices.quality = it }, shut)
        "container" -> Options("File type", link.containers, choices.container, { choices.container = it }, shut)
        "audio" -> Options("File type", link.audio, choices.audio, { choices.audio = it }, shut)
    }
}

@Composable
private fun Preview(link: ReadLink, modifier: Modifier) {
    Box(
        modifier
            .then(pictureShape())
            .clip(MaterialTheme.shapes.large)
            .background(LocalHanami.current.soft),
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
private fun Quiet(text: String, modifier: Modifier = Modifier) {
    Text(
        text,
        modifier,
        color = MaterialTheme.colorScheme.onSurfaceVariant,
        style = MaterialTheme.typography.bodyMedium,
    )
}

/** What to save it as: a round button each, wrapping when large words will not fit on one line. */
@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun Kinds(choices: ChoiceState, modifier: Modifier) {
    val scheme = MaterialTheme.colorScheme
    FlowRow(
        modifier.fillMaxWidth().selectableGroup(),
        horizontalArrangement = Arrangement.SpaceEvenly,
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        choices.link.types.forEach { option ->
            val on = choices.type == option.key
            Column(
                Modifier
                    .clip(MaterialTheme.shapes.medium)
                    .selectable(selected = on, role = Role.RadioButton) { choices.type = option.key }
                    .padding(horizontal = 6.dp, vertical = 2.dp),
                horizontalAlignment = Alignment.CenterHorizontally,
            ) {
                Box(
                    Modifier
                        .size(62.dp)
                        .clip(CircleShape)
                        .background(if (on) scheme.onSurface else LocalHanami.current.soft),
                    contentAlignment = Alignment.Center,
                ) {
                    Icon(
                        when (option.key) {
                            "video" -> Icons.Video
                            "audio" -> Icons.Audio
                            "gif" -> Icons.Gif
                            else -> Icons.Photo
                        },
                        contentDescription = null,
                        Modifier.size(25.dp),
                        tint = if (on) scheme.surface else scheme.onSurface,
                    )
                }
                Text(
                    option.label,
                    Modifier.padding(top = 8.dp),
                    color = if (on) scheme.onSurface else scheme.onSurfaceVariant,
                    fontSize = 13.sp,
                    fontWeight = if (on) FontWeight.SemiBold else FontWeight.Medium,
                    textAlign = TextAlign.Center,
                )
            }
        }
    }
}

/** What else there is to choose for the kind picked: a pane of rows, or a word about it. */
@Composable
private fun Details(choices: ChoiceState, onAsk: (String) -> Unit) {
    val link = choices.link
    when (choices.type) {
        "video" -> if (link.qualities.isNotEmpty() || link.containers.isNotEmpty()) {
            Pane {
                if (link.qualities.isNotEmpty()) {
                    ChoiceRow("Quality", link.qualities.labelOf(choices.quality), "row:quality") { onAsk("quality") }
                }
                if (link.containers.isNotEmpty()) {
                    ChoiceRow("File type", link.containers.labelOf(choices.container), "row:container") {
                        onAsk("container")
                    }
                }
            }
        }
        "audio" -> {
            val note = link.audioNotes[choices.audio].orEmpty()
            if (link.audio.isNotEmpty()) {
                Pane {
                    ChoiceRow("File type", link.audio.labelOf(choices.audio), "row:audio") { onAsk("audio") }
                    if (note.isNotEmpty()) {
                        Quiet(note, Modifier.padding(start = 18.dp, end = 18.dp, bottom = 12.dp))
                    }
                }
            } else if (note.isNotEmpty()) {
                Quiet(note, Modifier.padding(start = 6.dp, top = 20.dp, end = 6.dp))
            }
        }
        "image" -> Pane { FramePicker(choices) }
        "gif" -> if (link.gifNote.isNotEmpty()) {
            Quiet(link.gifNote, Modifier.padding(start = 6.dp, top = 20.dp, end = 6.dp))
        }
    }
}

private fun List<Option>.labelOf(key: String) = firstOrNull { it.key == key }?.label.orEmpty()

@Composable
private fun Pane(rows: @Composable () -> Unit) {
    Column(
        Modifier
            .padding(top = 20.dp, bottom = 4.dp)
            .fillMaxWidth()
            .clip(MaterialTheme.shapes.large)
            .background(LocalHanami.current.panel)
            .padding(vertical = 4.dp),
    ) { rows() }
}

@Composable
private fun ChoiceRow(name: String, chosen: String, tag: String, onClick: () -> Unit) {
    val quiet = MaterialTheme.colorScheme.onSurfaceVariant
    Row(
        Modifier
            .fillMaxWidth()
            .clickable(onClickLabel = "Change", role = Role.Button, onClick = onClick)
            .testTag(tag)
            .defaultMinSize(minHeight = 52.dp)
            .padding(horizontal = 18.dp, vertical = 8.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Text(name, fontSize = 15.sp)
        Text(
            chosen,
            Modifier.weight(1f).padding(start = 16.dp, end = 5.dp),
            color = quiet,
            fontSize = 15.sp,
            textAlign = TextAlign.End,
        )
        Icon(Icons.Forward, contentDescription = null, Modifier.size(17.dp), tint = quiet)
    }
}

/** One row's list, up from the bottom. Picking one sets it and sends the sheet back down. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun Options(
    title: String,
    options: List<Option>,
    chosen: String,
    onChoose: (String) -> Unit,
    onGone: () -> Unit,
) {
    val sheet = rememberModalBottomSheetState(skipPartiallyExpanded = true)
    val scope = rememberCoroutineScope()
    ModalBottomSheet(
        onDismissRequest = onGone,
        sheetState = sheet,
        containerColor = LocalHanami.current.panel,
    ) {
        Column(
            Modifier
                .verticalScroll(rememberScrollState())
                .padding(bottom = 12.dp)
                .selectableGroup(),
        ) {
            Text(
                title,
                Modifier.padding(start = 24.dp, end = 24.dp, bottom = 8.dp).semantics { heading() },
                style = MaterialTheme.typography.titleMedium,
                fontWeight = FontWeight.SemiBold,
            )
            options.forEach { option ->
                val on = option.key == chosen
                Row(
                    Modifier
                        .fillMaxWidth()
                        .selectable(selected = on, role = Role.RadioButton) {
                            onChoose(option.key)
                            scope.launch { sheet.hide() }.invokeOnCompletion { if (!sheet.isVisible) onGone() }
                        }
                        .testTag("option:${option.key}")
                        .defaultMinSize(minHeight = 52.dp)
                        .padding(horizontal = 24.dp, vertical = 10.dp),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Text(option.label, Modifier.weight(1f).padding(end = 12.dp), fontSize = 16.sp)
                    Box(Modifier.size(22.dp)) {
                        if (on) {
                            Icon(
                                Icons.Check,
                                contentDescription = null,
                                Modifier.fillMaxSize(),
                                tint = MaterialTheme.colorScheme.primary,
                            )
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun TickRow(choices: ChoiceState) {
    val total = choices.link.pieces.size
    val ticked = choices.ticked.size
    Row(Modifier.padding(start = 6.dp, top = 8.dp), verticalAlignment = Alignment.CenterVertically) {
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
    val shape = MaterialTheme.shapes.medium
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
            .background(LocalHanami.current.soft)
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
        Tick(on, Modifier.align(Alignment.TopEnd).padding(6.dp))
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
