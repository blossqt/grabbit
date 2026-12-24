package com.grabbit.nativeapp.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.Text
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.derivedStateOf
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.grabbit.nativeapp.engine.Kind
import com.grabbit.nativeapp.engine.Link
import com.grabbit.nativeapp.engine.State as Doing
import kotlinx.coroutines.launch

/** What can be done with one download: it comes up when one is held down. */
@Composable
fun ItemSheet(shelf: Shelf) {
    // Held here: both go on after the sheet that asked for them has gone.
    var details by rememberSaveable { mutableStateOf("") }
    var renaming by rememberSaveable { mutableStateOf("") }
    val id = shelf.sheet.value
    if (id.isNotEmpty()) key(id) { SheetFor(shelf, id, { details = id }, { renaming = id }) }
    if (details.isNotEmpty()) key(details) { DetailsSheet(shelf, details) { details = "" } }
    if (renaming.isNotEmpty()) key(renaming) { RenameDialog(shelf, renaming) { renaming = "" } }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun SheetFor(shelf: Shelf, id: String, onDetails: () -> Unit, onRename: () -> Unit) {
    val face = shelf.face(id).value
    val gone by remember(shelf, id) { derivedStateOf { shelf.download(id) == null } }
    if (face == null) {
        // After a restart the list may not have arrived yet; only a list that has can lack it.
        val starting by remember(shelf) { derivedStateOf { shelf.now.link == Link.STARTING } }
        LaunchedEffect(starting) { if (!starting) shelf.sheet.value = "" }
        return
    }
    val state = rememberModalBottomSheetState(skipPartiallyExpanded = true)
    val scope = rememberCoroutineScope()
    var leaving by remember { mutableStateOf(false) }

    // Slides away first, then does what was asked.
    fun leave(action: () -> Unit) {
        if (leaving) return
        leaving = true
        scope.launch {
            try {
                state.hide()
                shelf.sheet.value = ""
                action()
            } finally {
                leaving = false
            }
        }
    }
    LaunchedEffect(gone) { if (gone) leave {} }

    ModalBottomSheet(
        onDismissRequest = { shelf.sheet.value = "" },
        sheetState = state,
        containerColor = LocalHanami.current.panel,
    ) {
        Column(
            Modifier
                .fillMaxWidth()
                .verticalScroll(rememberScrollState())
                .testTag("sheet")
                .padding(bottom = 24.dp),
        ) {
            Row(Modifier.padding(horizontal = 20.dp), verticalAlignment = Alignment.CenterVertically) {
                Picture(face, Modifier.size(72.dp).clip(MaterialTheme.shapes.medium))
                SelectionContainer(Modifier.weight(1f).padding(start = 14.dp)) {
                    Text(
                        face.name,
                        style = MaterialTheme.typography.titleMedium,
                        fontWeight = FontWeight.SemiBold,
                        maxLines = 6,
                        overflow = TextOverflow.Ellipsis,
                    )
                }
            }
            Detail(shelf, id, face.state == Doing.ERROR)
            Actions(shelf, id, face, ::leave, onDetails, onRename)
        }
    }
}

/** Its own composable: a new speed composes this one line and nothing else. */
@Composable
private fun Detail(shelf: Shelf, id: String, failed: Boolean) {
    val line by remember(shelf, id) {
        var last = ""
        derivedStateOf { shelf.download(id)?.let(::detailLine)?.also { last = it } ?: last }
    }
    // Why something failed is worth reading in full, and copying.
    SelectionContainer(Modifier.padding(start = 20.dp, end = 20.dp, top = 12.dp)) {
        Text(
            line,
            color = if (failed) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurfaceVariant,
            style = MaterialTheme.typography.bodyMedium,
        )
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun Actions(
    shelf: Shelf,
    id: String,
    face: CardFace,
    leave: (() -> Unit) -> Unit,
    onDetails: () -> Unit,
    onRename: () -> Unit,
) {
    val one = listOf(id)
    FlowRow(
        Modifier.fillMaxWidth().padding(start = 8.dp, end = 8.dp, top = 22.dp),
        horizontalArrangement = Arrangement.SpaceEvenly,
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        if (face.finished) {
            Action(Icons.Open, "Open") { leave { shelf.engine.open(id) } }
            Action(Icons.Share, "Share") { leave { shelf.engine.share(one) } }
            if (face.kind == Kind.TORRENT) {
                when (face.state) {
                    Doing.SEEDING -> Action(Icons.Pause, "Stop seeding") { leave { shelf.engine.pause(one) } }
                    Doing.PAUSED -> Action(Icons.Play, "Resume") { leave { shelf.engine.resume(one) } }
                    Doing.ERROR -> Action(Icons.Retry, "Retry") { leave { shelf.engine.resume(one) } }
                    else -> Unit
                }
            }
        } else {
            val (icon, words) = when (face.state) {
                Doing.PAUSED -> Icons.Play to "Resume"
                Doing.ERROR -> Icons.Retry to "Retry"
                else -> Icons.Pause to "Pause"
            }
            Action(icon, words) { leave { shelf.toggle(id) } }
        }
        // A torrent keeps its names, so that it can be shared.
        if (face.finished && face.state == Doing.COMPLETED && face.kind != Kind.TORRENT) {
            Action(Icons.Paste, "Rename") { leave(onRename) }
        }
        Action(Icons.Document, "Details") { leave(onDetails) }
        Action(Icons.Check, "Select") { leave { shelf.select(one) } }
        Action(Icons.Trash, "Remove") { leave { shelf.askToRemove(one) } }
    }
}

/** A round button with its word under it, as the kinds on the link page. */
@Composable
private fun Action(icon: ImageVector, label: String, onClick: () -> Unit) {
    val width = 66.dp * LocalDensity.current.fontScale.coerceIn(1f, 1.8f)
    Column(
        Modifier
            .width(width)
            .clip(MaterialTheme.shapes.medium)
            .clickable(role = Role.Button, onClick = onClick),
        horizontalAlignment = Alignment.CenterHorizontally,
    ) {
        Box(
            Modifier.size(62.dp).background(LocalHanami.current.soft, CircleShape),
            contentAlignment = Alignment.Center,
        ) { Icon(icon, contentDescription = null, Modifier.size(25.dp)) }
        Text(
            label,
            Modifier.padding(top = 8.dp, bottom = 2.dp),
            color = MaterialTheme.colorScheme.onSurfaceVariant,
            fontSize = 13.sp,
            lineHeight = 17.sp,
            fontWeight = FontWeight.Medium,
            textAlign = TextAlign.Center,
            maxLines = 2,
            overflow = TextOverflow.Ellipsis,
        )
    }
}
