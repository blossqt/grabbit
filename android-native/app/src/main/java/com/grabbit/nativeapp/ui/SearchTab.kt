package com.grabbit.nativeapp.ui

import androidx.compose.foundation.LocalIndication
import androidx.compose.foundation.background
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.indication
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.calculateEndPadding
import androidx.compose.foundation.layout.calculateStartPadding
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.ime
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.grid.GridItemSpan
import androidx.compose.foundation.lazy.grid.LazyVerticalGrid
import androidx.compose.foundation.lazy.grid.itemsIndexed
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.selection.selectableGroup
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextField
import androidx.compose.material3.TextFieldDefaults
import androidx.compose.runtime.Composable
import androidx.compose.runtime.derivedStateOf
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.LocalFocusManager
import androidx.compose.ui.platform.LocalLayoutDirection
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.LayoutDirection
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.max
import androidx.compose.ui.unit.sp
import com.grabbit.nativeapp.engine.Link

/** Every download, narrowed by words and by kind. */
@Composable
fun SearchTab(shelf: Shelf, padding: PaddingValues, modifier: Modifier = Modifier) {
    val direction = LocalLayoutDirection.current
    val density = LocalDensity.current
    val keyboard = WindowInsets.ime
    // Room for the keyboard too, read only while laying out, so its sliding composes nothing.
    val room = remember(padding, keyboard, density) {
        object : PaddingValues {
            override fun calculateLeftPadding(layoutDirection: LayoutDirection): Dp = 0.dp
            override fun calculateRightPadding(layoutDirection: LayoutDirection): Dp = 0.dp
            override fun calculateTopPadding(): Dp = padding.calculateTopPadding()
            override fun calculateBottomPadding(): Dp = max(
                padding.calculateBottomPadding(),
                with(density) { keyboard.getBottom(this).toDp() },
            ) + 12.dp
        }
    }
    BoxWithConstraints(
        modifier.padding(
            start = padding.calculateStartPadding(direction),
            end = padding.calculateEndPadding(direction),
        ),
    ) {
        val grid = rememberPaneGrid(maxWidth, constraints.maxWidth)
        val found = shelf.found
        val panel = LocalHanami.current.panel
        LazyVerticalGrid(grid, Modifier.fillMaxSize(), rememberGridState(), contentPadding = room) {
            item(key = "title", span = { GridItemSpan(maxLineSpan) }, contentType = "title") {
                Text(
                    "Search",
                    Modifier
                        .padding(start = 24.dp, end = 24.dp, top = 24.dp, bottom = 16.dp)
                        .semantics { heading() },
                    color = MaterialTheme.colorScheme.onSurface,
                    fontSize = 26.sp,
                    lineHeight = 32.sp,
                    fontWeight = FontWeight.SemiBold,
                )
            }
            item(key = "field", span = { GridItemSpan(maxLineSpan) }, contentType = "field") { SearchField(shelf) }
            item(key = "kinds", span = { GridItemSpan(maxLineSpan) }, contentType = "kinds") { Kinds(shelf) }
            if (found.isEmpty()) {
                item(key = "empty", span = { GridItemSpan(maxLineSpan) }, contentType = "empty") { NoneFound(shelf) }
            } else {
                item(key = "top", span = { GridItemSpan(maxLineSpan) }, contentType = "top") {
                    Box(Modifier.paneTop(panel).heightIn(min = 22.dp))
                }
                itemsIndexed(found, key = { _, id -> id }, contentType = { _, _ -> "download" }) { index, id ->
                    val column = index % grid.count
                    val lastRow = index - column + grid.count >= found.size
                    DownloadCell(
                        shelf,
                        id,
                        Modifier.paneCell(
                            grid,
                            column,
                            endsRow = index == found.lastIndex,
                            gap = if (lastRow) 0.dp else 14.dp,
                            panel = panel,
                        ),
                    )
                }
                item(key = "end", span = { GridItemSpan(maxLineSpan) }, contentType = "end") { PaneBottom() }
            }
        }
    }
}

@Composable
private fun SearchField(shelf: Shelf) {
    val focus = LocalFocusManager.current
    val panel = LocalHanami.current.panel
    val words = shelf.searchWords.value
    TextField(
        value = words,
        onValueChange = { shelf.searchWords.value = it },
        modifier = Modifier.fillMaxWidth().padding(horizontal = 12.dp).testTag("search"),
        placeholder = { Text("Search your downloads", maxLines = 1) },
        leadingIcon = { Icon(Icons.Search, contentDescription = null, Modifier.size(20.dp)) },
        trailingIcon = if (words.isEmpty()) null else {
            {
                IconButton(onClick = { shelf.searchWords.value = "" }) {
                    Icon(Icons.Close, contentDescription = "Clear search", Modifier.size(20.dp))
                }
            }
        },
        singleLine = true,
        shape = CircleShape,
        keyboardOptions = KeyboardOptions(imeAction = ImeAction.Search),
        keyboardActions = KeyboardActions(onSearch = { focus.clearFocus() }),
        colors = TextFieldDefaults.colors(
            focusedContainerColor = panel,
            unfocusedContainerColor = panel,
            focusedIndicatorColor = Color.Transparent,
            unfocusedIndicatorColor = Color.Transparent,
        ),
    )
}

@Composable
private fun Kinds(shelf: Shelf) {
    val chosen = shelf.searchKind.value
    Row(
        Modifier
            .fillMaxWidth()
            .horizontalScroll(rememberScrollState())
            .selectableGroup()
            .padding(horizontal = 12.dp, vertical = 8.dp),
        horizontalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        KindFilters.forEach { (key, label) ->
            KindPill(label, chosen == key, { shelf.searchKind.value = key }, Modifier.testTag("kind:$key"))
        }
    }
}

@Composable
private fun KindPill(label: String, on: Boolean, onClick: () -> Unit, modifier: Modifier) {
    val scheme = MaterialTheme.colorScheme
    val interaction = remember { MutableInteractionSource() }
    // The touch target is taller than the pill.
    Box(
        modifier
            .selectable(
                selected = on,
                interactionSource = interaction,
                indication = null,
                role = Role.RadioButton,
                onClick = onClick,
            )
            .heightIn(min = 48.dp),
        contentAlignment = Alignment.Center,
    ) {
        Box(
            Modifier
                .heightIn(min = 40.dp)
                .clip(CircleShape)
                .background(if (on) scheme.onSurface else LocalHanami.current.soft)
                .indication(interaction, LocalIndication.current)
                .padding(horizontal = 18.dp, vertical = 8.dp),
            contentAlignment = Alignment.Center,
        ) {
            Text(
                label,
                color = if (on) scheme.surface else scheme.onSurface,
                style = MaterialTheme.typography.labelLarge,
                maxLines = 1,
            )
        }
    }
}

@Composable
private fun NoneFound(shelf: Shelf) {
    val words by remember(shelf) {
        derivedStateOf {
            when {
                shelf.now.link == Link.STARTING && shelf.now.downloads.isEmpty() -> "Starting…"
                shelf.searchWords.value.isNotBlank() || shelf.searchKind.value != "all" -> "Nothing matches"
                else -> "Nothing here yet"
            }
        }
    }
    EmptyPane(words)
}
