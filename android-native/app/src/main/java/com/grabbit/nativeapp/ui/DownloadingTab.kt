package com.grabbit.nativeapp.ui

import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.background
import androidx.compose.foundation.combinedClickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.defaultMinSize
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyListScope
import androidx.compose.foundation.lazy.LazyListState
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.shape.CornerSize
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.Immutable
import androidx.compose.runtime.derivedStateOf
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.runtime.structuralEqualityPolicy
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.drawBehind
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.RectangleShape
import androidx.compose.ui.layout.layout
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.LocalWindowInfo
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.selected
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Constraints
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.LayoutDirection
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.grabbit.nativeapp.engine.Link
import com.grabbit.nativeapp.engine.State

/** What is not on the phone yet, by what it is doing. Compared by value, so a tick changes nothing. */
@Immutable
private data class Groups(val going: List<String>, val paused: List<String>, val failed: List<String>)

/** The downloads under way, waiting, paused and failed. */
@Composable
fun DownloadingTab(
    shelf: Shelf,
    padding: PaddingValues,
    moving: () -> Boolean,
    modifier: Modifier = Modifier,
    state: LazyListState = rememberLazyListState(),
) {
    val groups by remember(shelf) {
        derivedStateOf(structuralEqualityPolicy()) {
            val going = ArrayList<String>()
            val paused = ArrayList<String>()
            val failed = ArrayList<String>()
            shelf.unfinished.forEach { id ->
                when (shelf.download(id)?.state) {
                    null -> Unit
                    State.PAUSED -> paused += id
                    State.ERROR -> failed += id
                    else -> going += id
                }
            }
            Groups(going, paused, failed)
        }
    }
    val starting by remember(shelf) { derivedStateOf { shelf.now.link == Link.STARTING } }
    val headerShown = remember(state) { derivedStateOf { state.firstVisibleItemIndex == 0 } }
    val top = padding.calculateTopPadding()

    LazyColumn(modifier.fillMaxSize(), state = state, contentPadding = padding) {
        item(key = "header", contentType = "header") {
            Header(shelf, top) { headerShown.value && moving() }
        }
        item(key = "note", contentType = "note") { EngineNote(shelf) }
        // Not while starting: the list may simply not have arrived yet.
        val empty = groups.going.isEmpty() && groups.paused.isEmpty() && groups.failed.isEmpty()
        if (empty && !starting) {
            item(key = "empty", contentType = "empty") { Empty(Modifier.animateItem()) }
        }
        group(shelf, groups.going, null)
        group(shelf, groups.paused, "Paused")
        group(shelf, groups.failed, "Failed")
    }
}

/** A title and one pane, made of an item for each download so that only those in view exist. */
private fun LazyListScope.group(shelf: Shelf, ids: List<String>, title: String?) {
    if (ids.isEmpty()) return
    if (title != null) {
        item(key = "title:$title", contentType = "title") {
            GroupTitle(title, Modifier.animateItem().padding(start = 24.dp, top = 24.dp, end = 24.dp, bottom = 11.dp))
        }
    }
    itemsIndexed(ids, key = { _, id -> id }, contentType = { _, _ -> "download" }) { index, id ->
        val first = index == 0
        val last = index == ids.lastIndex
        val large = MaterialTheme.shapes.large
        val square = CornerSize(0.dp)
        val shape = when {
            first && last -> large
            first -> large.copy(bottomStart = square, bottomEnd = square)
            last -> large.copy(topStart = square, topEnd = square)
            else -> RectangleShape
        }
        DownloadRow(
            shelf,
            id,
            Modifier
                .animateItem()
                .padding(horizontal = 12.dp)
                .clip(shape)
                .background(LocalHanami.current.panel)
                .padding(top = if (first) 8.dp else 0.dp, bottom = if (last) 8.dp else 0.dp),
        )
    }
}

/** The flowers from the very top of the screen, and the title under the small one. */
@Composable
private fun Header(shelf: Shelf, top: Dp, moving: () -> Boolean) {
    val window = LocalWindowInfo.current.containerSize
    // Narrower on a phone on its side, where the flowers would otherwise fill the screen.
    val wide = with(LocalDensity.current) { minOf(window.width * 0.75f, window.height * 0.45f).toDp() }
        .coerceAtMost(305.dp)
    Box(Modifier.fillMaxWidth().defaultMinSize(minHeight = (wide - top).coerceAtLeast(0.dp))) {
        Blossom(
            Modifier.align(Alignment.TopEnd).hang(top).padding(end = 2.dp).width(wide),
            moving,
        )
        Column(
            Modifier.padding(
                start = 24.dp,
                top = (wide * 0.49f - top).coerceAtLeast(8.dp),
                end = 24.dp,
                bottom = 16.dp,
            ),
        ) {
            Text(
                "Downloading",
                Modifier.semantics { heading() },
                fontSize = 26.sp,
                lineHeight = 32.sp,
                fontWeight = FontWeight.SemiBold,
            )
            Speed(shelf)
        }
    }
}

/** Takes no height, and draws from that far above: the flowers hang over what is beside them. */
private fun Modifier.hang(above: Dp) = layout { measurable, constraints ->
    val placeable = measurable.measure(constraints.copy(minHeight = 0, maxHeight = Constraints.Infinity))
    layout(placeable.width, 0) { placeable.place(0, -above.roundToPx()) }
}

/** Its own composable: a new speed composes this one line and nothing else. */
@Composable
private fun Speed(shelf: Shelf) {
    val words by remember(shelf) {
        derivedStateOf {
            val now = shelf.now
            listOf(
                if (now.downSpeed > 0) "↓ ${humanSpeed(now.downSpeed)}" else "",
                if (now.upSpeed > 0) "↑ ${humanSpeed(now.upSpeed)}" else "",
            ).filter { it.isNotEmpty() }.joinToString("   ")
        }
    }
    if (words.isNotEmpty()) {
        Text(
            words,
            Modifier.padding(top = 4.dp),
            color = MaterialTheme.colorScheme.onSurfaceVariant,
            style = MaterialTheme.typography.bodyMedium,
        )
    }
}

/** Says when the downloader is not simply running. Nothing at all otherwise. */
@Composable
private fun EngineNote(shelf: Shelf) {
    val note by remember(shelf) {
        derivedStateOf {
            val now = shelf.now
            when {
                now.link == Link.STARTING -> "Starting…"
                now.link == Link.STOPPED -> "The downloader has stopped"
                now.held -> "Waiting for Wi-Fi"
                else -> ""
            }
        }
    }
    if (note.isNotEmpty()) {
        Text(
            note,
            Modifier.padding(start = 24.dp, end = 24.dp, bottom = 10.dp),
            color = MaterialTheme.colorScheme.onSurfaceVariant,
            style = MaterialTheme.typography.bodyMedium,
        )
    }
}

@Composable
private fun Empty(modifier: Modifier) {
    Column(
        modifier.fillMaxWidth().padding(horizontal = 40.dp, vertical = 48.dp),
        horizontalAlignment = Alignment.CenterHorizontally,
        verticalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        Text(
            "Nothing downloading",
            style = MaterialTheme.typography.titleMedium,
            fontWeight = FontWeight.SemiBold,
            textAlign = TextAlign.Center,
        )
        Text(
            "Tap + to paste a link.",
            color = MaterialTheme.colorScheme.onSurfaceVariant,
            style = MaterialTheme.typography.bodyMedium,
            textAlign = TextAlign.Center,
        )
    }
}

@OptIn(ExperimentalFoundationApi::class)
@Composable
private fun DownloadRow(shelf: Shelf, id: String, modifier: Modifier) {
    val face = shelf.face(id).value ?: return
    val selected by shelf.isSelected(id)
    val selecting = shelf.selecting
    val failed = face.state == State.ERROR
    Row(
        modifier
            .fillMaxWidth()
            // combinedClickable gives the long-press haptic itself.
            .combinedClickable(
                onClickLabel = when {
                    selecting -> if (selected) "Untick" else "Tick"
                    face.state.idle -> "Resume"
                    else -> "Show options"
                },
                onLongClickLabel = if (selecting) null else "Show options",
                onClick = { shelf.tap(id) },
                onLongClick = { shelf.hold(id) },
            )
            .testTag("card:$id")
            .semantics { this.selected = selected }
            .padding(horizontal = 12.dp, vertical = 9.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Box {
            Picture(face, Modifier.size(66.dp).clip(MaterialTheme.shapes.medium))
            if (selecting) Tick(selected, Modifier.align(Alignment.TopEnd).padding(4.dp))
        }
        Column(Modifier.weight(1f).padding(horizontal = 13.dp)) {
            Text(
                face.name,
                fontSize = 15.sp,
                lineHeight = 20.sp,
                fontWeight = FontWeight.Medium,
                maxLines = 2,
                overflow = TextOverflow.Ellipsis,
            )
            Line(shelf, id, failed)
            if (!failed) Bar(shelf.progress(id))
        }
        if (!selecting) {
            val (icon, words) = when (face.state) {
                State.PAUSED -> Icons.Play to "Resume"
                State.ERROR -> Icons.Retry to "Retry"
                else -> Icons.Pause to "Pause"
            }
            RoundButton(icon, words, { shelf.toggle(id) })
        }
    }
}

/** Its own composable, as the speed is. A failure is worth reading in full. */
@Composable
private fun Line(shelf: Shelf, id: String, failed: Boolean) {
    val words by remember(shelf, id) {
        var last = "" // kept while a removed row fades out
        derivedStateOf { shelf.download(id)?.let(::shortLine)?.also { last = it } ?: last }
    }
    Text(
        words,
        Modifier.padding(top = 4.dp),
        color = if (failed) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurfaceVariant,
        fontSize = 12.sp,
        lineHeight = 16.sp,
        maxLines = if (failed) 4 else 3,
        overflow = TextOverflow.Ellipsis,
    )
}

/** Only redraws as it glides: no composition, no layout. */
@Composable
private fun Bar(progress: () -> Float) {
    val shown = glide(progress)
    val color = MaterialTheme.colorScheme.primary
    val track = LocalHanami.current.track
    Box(
        Modifier
            .padding(top = 9.dp)
            .fillMaxWidth()
            .height(4.dp)
            .drawBehind {
                val round = CornerRadius(size.height / 2)
                drawRoundRect(track, cornerRadius = round)
                val fraction = shown()
                if (fraction > 0f) {
                    val done = maxOf(size.height, size.width * fraction)
                    val left = if (layoutDirection == LayoutDirection.Rtl) size.width - done else 0f
                    drawRoundRect(color, Offset(left, 0f), Size(done, size.height), round)
                }
            },
    )
}
