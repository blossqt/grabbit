package com.grabbit.nativeapp.ui

import androidx.compose.animation.core.Animatable
import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.IndicationNodeFactory
import androidx.compose.foundation.LocalIndication
import androidx.compose.foundation.background
import androidx.compose.foundation.combinedClickable
import androidx.compose.foundation.indication
import androidx.compose.foundation.interaction.InteractionSource
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.interaction.PressInteraction
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.calculateEndPadding
import androidx.compose.foundation.layout.calculateStartPadding
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyRow
import androidx.compose.foundation.lazy.grid.GridCells
import androidx.compose.foundation.lazy.grid.GridItemSpan
import androidx.compose.foundation.lazy.grid.LazyGridState
import androidx.compose.foundation.lazy.grid.LazyVerticalGrid
import androidx.compose.foundation.lazy.grid.itemsIndexed
import androidx.compose.foundation.lazy.grid.rememberLazyGridState
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.layout.LazyLayoutCacheWindow
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.Immutable
import androidx.compose.runtime.derivedStateOf
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.drawBehind
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.drawscope.ContentDrawScope
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.drawscope.scale
import androidx.compose.ui.layout.LocalPinnableContainer
import androidx.compose.ui.layout.layout
import androidx.compose.ui.node.DelegatableNode
import androidx.compose.ui.node.DrawModifierNode
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.LocalLayoutDirection
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.selected
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Constraints
import androidx.compose.ui.unit.Density
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.LayoutDirection
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.min
import androidx.compose.ui.unit.sp
import com.grabbit.nativeapp.engine.Download
import com.grabbit.nativeapp.engine.Kind
import com.grabbit.nativeapp.engine.Link
import com.grabbit.nativeapp.engine.State as Doing
import kotlinx.coroutines.launch

// The pane in the drawing: its margin on the page, the room inside it, the gap between pictures.
private val PaneMargin = 12.dp
private val PaneInner = 12.dp
private val CellGap = 9.dp
private val RowGap = 14.dp
private val PaneRadius = 22.dp

/**
 * The columns of a grid lying on a pane. The outer two are wider by the pane's margin and padding,
 * so every picture is the same size and each cell can draw its own slice of the pane, seamlessly.
 */
@Immutable
internal data class PaneGrid(private val widths: List<Int>) : GridCells {
    val count: Int get() = widths.size

    override fun Density.calculateCrossAxisCellSizes(availableSize: Int, spacing: Int): List<Int> = widths

    /** Where a column starts, and the width of them all, in pixels. */
    fun startOf(column: Int): Int {
        var x = 0
        for (i in 0 until column) x += widths[i]
        return x
    }

    val total: Int get() = startOf(count)
}

@Composable
internal fun rememberPaneGrid(width: Dp, widthPx: Int): PaneGrid {
    val density = LocalDensity.current
    return remember(width, widthPx, density) {
        // Three on any phone held upright, more where there is room.
        val count = ((width - (PaneMargin + PaneInner) * 2 + CellGap) / (100.dp + CellGap)).toInt()
            .coerceAtLeast(3)
        with(density) {
            val outer = (PaneMargin + PaneInner).roundToPx()
            val gap = CellGap.roundToPx()
            val picture = (widthPx - 2 * outer - (count - 1) * gap) / count
            val first = outer + picture + gap / 2
            val middle = picture + gap
            PaneGrid(List(count) {
                when (it) {
                    0 -> first
                    count - 1 -> widthPx - first - middle * (count - 2)
                    else -> middle
                }
            })
        }
    }
}

/**
 * One cell's slice of the pane, and its room inside it. endsRow: the last of a short row, which
 * draws the pane on to the far edge. gap: the room under it.
 */
internal fun Modifier.paneCell(grid: PaneGrid, column: Int, endsRow: Boolean, gap: Dp, panel: Color): Modifier {
    val first = column == 0
    val last = column == grid.count - 1
    return drawBehind {
        val margin = PaneMargin.roundToPx()
        val from = if (first) margin.toFloat() else 0f
        val to = if (last || endsRow) (grid.total - margin - grid.startOf(column)).toFloat() else size.width
        val left = if (layoutDirection == LayoutDirection.Ltr) from else size.width - to
        // A little past the bottom: a name in a taller script must not leave notches beside it.
        drawRect(panel, Offset(left, 0f), Size(to - from, size.height + 6.dp.toPx()))
    }.padding(
        start = if (first) PaneMargin + PaneInner else CellGap / 2,
        end = if (last) PaneMargin + PaneInner else CellGap / 2,
        bottom = gap,
    )
}

/** The pane's rounded top or bottom edge, and the words lying on it when nothing else does. */
internal fun Modifier.paneTop(panel: Color): Modifier =
    fillMaxWidth().padding(horizontal = PaneMargin)
        .background(panel, RoundedCornerShape(topStart = PaneRadius, topEnd = PaneRadius))

@Composable
internal fun PaneBottom() {
    Box(
        Modifier.fillMaxWidth().padding(horizontal = PaneMargin).height(PaneRadius).background(
            LocalHanami.current.panel,
            RoundedCornerShape(bottomStart = PaneRadius, bottomEnd = PaneRadius),
        ),
    )
}

/** A pane with only words on it, for when there is nothing to show. */
@Composable
internal fun EmptyPane(title: String, about: String = "") {
    Column(
        Modifier
            .fillMaxWidth()
            .padding(horizontal = PaneMargin)
            .background(LocalHanami.current.panel, MaterialTheme.shapes.large)
            .padding(horizontal = 28.dp, vertical = 48.dp),
        horizontalAlignment = Alignment.CenterHorizontally,
    ) {
        Text(
            title,
            style = MaterialTheme.typography.titleMedium,
            fontWeight = FontWeight.SemiBold,
            textAlign = TextAlign.Center,
        )
        if (about.isNotEmpty()) {
            Text(
                about,
                Modifier.padding(top = 8.dp),
                color = MaterialTheme.colorScheme.onSurfaceVariant,
                style = MaterialTheme.typography.bodyMedium,
                textAlign = TextAlign.Center,
            )
        }
    }
}

/** The finished downloads by day, under the flowers and whatever is still on its way. */
@Composable
fun HomeTab(
    shelf: Shelf,
    padding: PaddingValues,
    moving: () -> Boolean,
    onShowDownloading: () -> Unit,
    modifier: Modifier = Modifier,
    state: LazyGridState = rememberGridState(),
    notice: (@Composable () -> Unit)? = null,
) {
    val direction = LocalLayoutDirection.current
    val top = padding.calculateTopPadding()
    val empty by remember(shelf) {
        derivedStateOf { shelf.days.isEmpty() && shelf.unfinished.isEmpty() && shelf.now.link != Link.STARTING }
    }
    // Still while the page scrolls: every bit of a frame's time is the scrolling's then.
    val flowersMove = remember(moving, state) {
        { moving() && state.firstVisibleItemIndex == 0 && !state.isScrollInProgress }
    }

    BoxWithConstraints(
        modifier.padding(
            start = padding.calculateStartPadding(direction),
            end = padding.calculateEndPadding(direction),
        ),
    ) {
        val grid = rememberPaneGrid(maxWidth, constraints.maxWidth)
        // 300 dp on the drawing's page; held back where the screen is short, or it would be all flowers.
        val flowers = min(min(maxWidth * 0.75f, 305.dp), maxHeight * 0.52f)
        val days = shelf.days
        val panel = LocalHanami.current.panel
        LazyVerticalGrid(
            columns = grid,
            modifier = Modifier.fillMaxSize(),
            state = state,
            contentPadding = PaddingValues(top = top, bottom = padding.calculateBottomPadding() + 12.dp),
        ) {
            item(key = "header", span = { GridItemSpan(maxLineSpan) }, contentType = "header") {
                // Kept while it is out of sight. Making the flowers and every ring again on the way
                // back up took several frames' time.
                val pinnable = LocalPinnableContainer.current
                DisposableEffect(pinnable) {
                    val pin = pinnable?.pin()
                    onDispose { pin?.release() }
                }
                Header(shelf, top, flowers, flowersMove, onShowDownloading)
            }
            if (notice != null) {
                item(key = "notice", span = { GridItemSpan(maxLineSpan) }, contentType = "notice") { notice() }
            }
            days.forEachIndexed { number, day ->
                item(key = "day:${day.label}", span = { GridItemSpan(maxLineSpan) }, contentType = "day") {
                    val start = if (number == 0) Modifier.paneTop(panel)
                    else Modifier.fillMaxWidth().padding(horizontal = PaneMargin).background(panel)
                    GroupTitle(
                        day.label,
                        start.padding(
                            start = 16.dp,
                            end = 16.dp,
                            top = if (number == 0) 17.dp else 13.dp,
                            bottom = 11.dp,
                        ),
                    )
                }
                itemsIndexed(day.ids, key = { _, id -> id }, contentType = { _, _ -> "download" }) { index, id ->
                    val column = index % grid.count
                    val lastRow = index - column + grid.count >= day.ids.size
                    DownloadCell(
                        shelf,
                        id,
                        Modifier.paneCell(
                            grid,
                            column,
                            endsRow = index == day.ids.lastIndex,
                            gap = if (lastRow) 0.dp else RowGap,
                            panel = panel,
                        ),
                    )
                }
            }
            if (days.isNotEmpty()) {
                item(key = "end", span = { GridItemSpan(maxLineSpan) }, contentType = "end") { PaneBottom() }
            }
            if (empty) {
                item(key = "empty", span = { GridItemSpan(maxLineSpan) }, contentType = "empty") {
                    EmptyPane("Nothing here yet", "Tap + to paste a link, or share one to Grabbit from another app.")
                }
            }
        }
    }
}

@Composable
private fun Header(
    shelf: Shelf,
    top: Dp,
    flowers: Dp,
    moving: () -> Boolean,
    onShowDownloading: () -> Unit,
) {
    val busy by remember(shelf) { derivedStateOf { shelf.unfinished.isNotEmpty() } }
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
    // The flowers are as tall as wide. With nothing on its way the pane moves up, and tucks
    // only the lowest buds under its edge.
    val hang = flowers * (if (busy) 1f else 0.88f)
    Box(Modifier.fillMaxWidth().heightIn(min = (hang - top).coerceAtLeast(0.dp))) {
        Blossom(
            Modifier
                .align(Alignment.TopEnd)
                .padding(end = 2.dp)
                // From the very top of the screen, and taking no height of its own.
                .layout { measurable, constraints ->
                    val placed = measurable.measure(constraints.copy(minHeight = 0, maxHeight = Constraints.Infinity))
                    layout(placed.width, 0) { placed.place(0, -top.roundToPx()) }
                }
                .width(if (busy) flowers * 0.66f else flowers),
            moving,
        )
        // After the flowers, so the title and the rings lie over them.
        Column(Modifier.fillMaxWidth().padding(bottom = 20.dp)) {
            Text(
                "Grabbit",
                Modifier
                    .padding(
                        start = 22.dp,
                        end = 22.dp,
                        top = (flowers * (142f / 300f) - top).coerceAtLeast(12.dp),
                        bottom = 20.dp,
                    )
                    .semantics { heading() },
                style = TextStyle(fontFamily = TitleFont, fontSize = 40.sp, letterSpacing = (-0.8).sp),
                color = MaterialTheme.colorScheme.onSurface,
                maxLines = 1,
                softWrap = false,
            )
            if (busy) Stories(shelf, onShowDownloading)
            if (note.isNotEmpty()) {
                Text(
                    note,
                    Modifier.padding(start = 22.dp, end = 22.dp, top = if (busy) 8.dp else 0.dp),
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                    style = MaterialTheme.typography.bodySmall,
                    maxLines = 2,
                    overflow = TextOverflow.Ellipsis,
                )
            }
        }
    }
}

@Composable
private fun Stories(shelf: Shelf, onShowDownloading: () -> Unit) {
    // Wider with larger text, so the words under a ring still fit.
    val width = 84.dp * LocalDensity.current.fontScale.coerceIn(1f, 1.6f)
    LazyRow(
        contentPadding = PaddingValues(horizontal = 20.dp),
        horizontalArrangement = Arrangement.spacedBy(16.dp),
    ) {
        items(shelf.unfinished, key = { it }, contentType = { "story" }) { id ->
            Story(shelf, id, onShowDownloading, Modifier.animateItem().width(width))
        }
    }
}

/** One download on its way: its picture in a ring that fills. */
@Composable
private fun Story(shelf: Shelf, id: String, onShowDownloading: () -> Unit, modifier: Modifier) {
    val face = shelf.face(id).value ?: return
    val selected by shelf.isSelected(id)
    val scheme = MaterialTheme.colorScheme
    val track = LocalHanami.current.track
    val tint = when (face.state) {
        Doing.ERROR -> scheme.error
        Doing.PAUSED -> scheme.outline
        else -> scheme.primary
    }
    val shown = glide(shelf.progress(id))
    val interaction = remember { MutableInteractionSource() }
    Column(
        modifier
            .combinedClickable(
                interactionSource = interaction,
                indication = null,
                role = Role.Button,
                onLongClick = { shelf.hold(id) },
                onClick = { if (shelf.selecting) shelf.flip(id) else onShowDownloading() },
            )
            .testTag("story:$id")
            .semantics { this.selected = selected },
        horizontalAlignment = Alignment.CenterHorizontally,
    ) {
        Box {
            Box(
                Modifier
                    .size(76.dp)
                    .clip(CircleShape)
                    .indication(interaction, LocalIndication.current)
                    .drawBehind {
                        val line = 3.dp.toPx()
                        val corner = Offset(line / 2, line / 2)
                        val arc = Size(size.width - line, size.height - line)
                        // The page's colour inside, so the gap stays clean over the flowers.
                        drawCircle(scheme.surface)
                        drawArc(track, 0f, 360f, false, corner, arc, style = Stroke(line))
                        drawArc(tint, -90f, 360f * shown(), false, corner, arc, style = Stroke(line))
                    },
                contentAlignment = Alignment.Center,
            ) {
                Picture(face, Modifier.size(64.dp).clip(CircleShape), glyphSize = 24.dp)
            }
            // Outside the circle's clip, which would cut its corner off.
            if (shelf.selecting) Tick(selected, Modifier.align(Alignment.TopEnd))
        }
        Text(
            face.name,
            Modifier.padding(top = 7.dp),
            color = scheme.onSurface,
            style = TextStyle(fontSize = 12.sp, lineHeight = 16.sp, fontWeight = FontWeight.Medium),
            maxLines = 1,
            overflow = TextOverflow.Ellipsis,
        )
        StateWords(
            shelf,
            id,
            color = when (face.state) {
                Doing.ERROR -> scheme.error
                Doing.PAUSED, Doing.QUEUED -> scheme.onSurfaceVariant
                else -> scheme.primary
            },
        )
    }
}

private fun stateWords(download: Download): String = when {
    download.state == Doing.ERROR -> "Failed"
    download.state == Doing.PAUSED -> "Paused"
    download.state == Doing.QUEUED -> "Waiting"
    download.state != Doing.DOWNLOADING && download.progress <= 0f -> "Waiting"
    else -> "${(download.progress * 100).toInt()}%"
}

/** Its own composable: a tick composes this one line and nothing else. */
@Composable
private fun StateWords(shelf: Shelf, id: String, color: Color, modifier: Modifier = Modifier) {
    val words by remember(shelf, id) { derivedStateOf { shelf.download(id)?.let(::stateWords).orEmpty() } }
    Text(
        words,
        modifier.padding(top = 2.dp),
        color = color,
        style = TextStyle(fontSize = 12.sp, lineHeight = 16.sp),
        maxLines = 1,
        overflow = TextOverflow.Ellipsis,
    )
}

/** What a finger on a cell does: it goes in a little. */
private object PressedIn : IndicationNodeFactory {
    override fun create(interactionSource: InteractionSource): DelegatableNode = PressedInNode(interactionSource)
    override fun equals(other: Any?) = other === this
    override fun hashCode() = 1
}

private class PressedInNode(private val source: InteractionSource) : Modifier.Node(), DrawModifierNode {
    private val pressed = Animatable(0f)

    override fun onAttach() {
        coroutineScope.launch {
            source.interactions.collect { interaction ->
                val to = when (interaction) {
                    is PressInteraction.Press -> 1f
                    is PressInteraction.Release, is PressInteraction.Cancel -> 0f
                    else -> return@collect
                }
                // A new one takes over from the one under way.
                launch { pressed.animateTo(to) }
            }
        }
    }

    override fun ContentDrawScope.draw() {
        val by = pressed.value
        if (by == 0f) {
            drawContent()
            return
        }
        val cell = this
        scale(1f - 0.04f * by) { cell.drawContent() }
    }
}

/** Rows a little beyond the screen are made in the time left over between frames, and kept a while. */
@OptIn(ExperimentalFoundationApi::class)
@Composable
internal fun rememberGridState(): LazyGridState {
    val window = remember { LazyLayoutCacheWindow(ahead = 480.dp, behind = 320.dp) }
    return rememberLazyGridState(cacheWindow = window)
}

/**
 * One download in a grid: its picture, name and size. One still on its way has a bar on the
 * picture and says how far it is. modifier is the room round it, which a tap does not reach.
 */
@Composable
internal fun DownloadCell(shelf: Shelf, id: String, modifier: Modifier = Modifier) {
    val face = shelf.face(id).value
    val selected by shelf.isSelected(id)
    val selecting = shelf.selecting
    val scheme = MaterialTheme.colorScheme
    Box(modifier) {
        if (face == null) return@Box
        Column(
            Modifier
                .fillMaxWidth()
                // combinedClickable gives the long-press haptic itself. With no source of ours it
                // makes nothing for presses until the first one: most cells only scroll by.
                .combinedClickable(
                    interactionSource = null,
                    indication = PressedIn,
                    onLongClick = { shelf.hold(id) },
                    onClick = { shelf.tap(id) },
                )
                .testTag("card:$id")
                .semantics { this.selected = selected },
        ) {
            Box(
                Modifier
                    .fillMaxWidth()
                    .aspectRatio(1f)
                    .clip(MaterialTheme.shapes.medium),
            ) {
                Picture(face, Modifier.fillMaxSize(), glyphSize = 30.dp)
                if (selecting && !selected) {
                    Box(Modifier.fillMaxSize().background(Color.Black.copy(alpha = 0.35f)))
                }
                if (face.state == Doing.SEEDING && face.kind == Kind.TORRENT) {
                    Box(
                        Modifier
                            .align(Alignment.BottomStart)
                            .padding(6.dp)
                            .size(22.dp)
                            .background(Color.Black.copy(alpha = 0.55f), CircleShape),
                        contentAlignment = Alignment.Center,
                    ) { Icon(Icons.Seed, contentDescription = "Seeding", Modifier.size(14.dp), tint = Color.White) }
                }
                if (!face.finished) CellBar(shelf, id, face.state, Modifier.align(Alignment.BottomCenter))
                if (selecting) Tick(selected, Modifier.align(Alignment.TopEnd).padding(6.dp))
            }
            Text(
                face.name,
                Modifier.padding(start = 3.dp, end = 3.dp, top = 7.dp),
                color = scheme.onSurface,
                style = TextStyle(fontSize = 13.sp, lineHeight = 18.sp, fontWeight = FontWeight.Medium),
                maxLines = 1,
                overflow = TextOverflow.Ellipsis,
            )
            if (face.finished) {
                Text(
                    face.size,
                    Modifier.padding(start = 3.dp, end = 3.dp, top = 2.dp),
                    color = scheme.onSurfaceVariant,
                    style = TextStyle(fontSize = 12.sp, lineHeight = 16.sp),
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                )
            } else {
                StateWords(
                    shelf,
                    id,
                    color = if (face.state == Doing.ERROR) scheme.error else scheme.onSurfaceVariant,
                    modifier = Modifier.padding(horizontal = 3.dp),
                )
            }
            Spacer(Modifier.height(1.dp))
        }
    }
}

/** The thin bar lying on a picture. Dark behind, to be seen on any picture. */
@Composable
private fun CellBar(shelf: Shelf, id: String, state: Doing, modifier: Modifier) {
    val color = when (state) {
        Doing.ERROR -> MaterialTheme.colorScheme.error
        Doing.PAUSED -> Color.White.copy(alpha = 0.75f)
        else -> LocalHanami.current.accent
    }
    val shown = glide(shelf.progress(id))
    Box(
        modifier
            .padding(8.dp)
            .fillMaxWidth()
            .height(4.dp)
            .clip(CircleShape)
            .drawBehind {
                drawRect(Color.Black.copy(alpha = 0.45f))
                val done = size.width * shown()
                val x = if (layoutDirection == LayoutDirection.Ltr) 0f else size.width - done
                drawRect(color, Offset(x, 0f), Size(done, size.height))
            },
    )
}
