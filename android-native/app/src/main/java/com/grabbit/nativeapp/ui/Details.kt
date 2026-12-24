package com.grabbit.nativeapp.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.selection.selectableGroup
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.text.selection.SelectionContainer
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
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.LocalLifecycleOwner
import androidx.lifecycle.repeatOnLifecycle
import com.grabbit.nativeapp.engine.EngineException
import com.grabbit.nativeapp.engine.Link
import kotlinx.coroutines.delay
import org.json.JSONArray
import org.json.JSONObject

/** The answer to 'details' (PROTOCOL.md): Python has put everything into words. */
private data class More(
    val general: List<Pair<String, String>>,
    val files: List<FileRow>,
    val peers: List<PeerRow>,
    val trackers: List<Pair<String, String>>,
    val log: List<String>,
)

private data class FileRow(val name: String, val size: String, val done: String, val openable: Boolean)

private data class PeerRow(val address: String, val client: String, val down: String, val up: String, val progress: String)

private fun <T> JSONArray?.read(one: (JSONArray, Int) -> T): List<T> =
    if (this == null) emptyList() else List(length()) { one(this, it) }

private fun JSONArray?.pairs(): List<Pair<String, String>> = read { list, i ->
    val pair = list.optJSONArray(i)
    pair?.optString(0).orEmpty() to pair?.optString(1).orEmpty()
}

private fun parseMore(json: JSONObject) = More(
    general = json.optJSONArray("general").pairs(),
    files = json.optJSONArray("files").read { list, i ->
        val file = list.optJSONObject(i) ?: JSONObject()
        FileRow(file.optString("name"), file.optString("size"), file.optString("done"), file.optBoolean("openable"))
    },
    peers = json.optJSONArray("peers").read { list, i ->
        val peer = list.optJSONObject(i) ?: JSONObject()
        PeerRow(
            peer.optString("address"), peer.optString("client"), peer.optString("down"),
            peer.optString("up"), peer.optString("progress"),
        )
    },
    trackers = json.optJSONArray("trackers").pairs(),
    log = json.optJSONArray("log").read { list, i -> list.optString(i) },
)

/** Everything about one download, in tabs, asked for again while it is open. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun DetailsSheet(shelf: Shelf, id: String, onClose: () -> Unit) {
    val face = shelf.face(id).value
    val gone by remember(shelf, id) {
        derivedStateOf { shelf.now.link != Link.STARTING && shelf.download(id) == null }
    }
    LaunchedEffect(gone) { if (gone) onClose() }

    var more by remember { mutableStateOf<More?>(null) }
    var trouble by remember { mutableStateOf("") }
    // A tab that has had something stays: peers come and go.
    var had by remember { mutableStateOf(setOf("General")) }
    var tab by rememberSaveable { mutableStateOf("General") }

    val owner = LocalLifecycleOwner.current
    LaunchedEffect(id, owner) {
        // Not while the app is out of sight: asking keeps the downloader awake.
        owner.lifecycle.repeatOnLifecycle(Lifecycle.State.STARTED) {
            while (true) {
                try {
                    val answer = shelf.engine.ask("details", JSONObject().put("task", id)) as? JSONObject
                        ?: throw EngineException("The downloader's answer made no sense")
                    val read = parseMore(answer)
                    had = had + listOfNotNull(
                        "Files".takeIf { read.files.isNotEmpty() },
                        "Peers".takeIf { read.peers.isNotEmpty() },
                        "Trackers".takeIf { read.trackers.isNotEmpty() },
                        "Log".takeIf { read.log.isNotEmpty() },
                    )
                    more = read
                    trouble = ""
                } catch (e: EngineException) {
                    trouble = e.message.orEmpty()
                }
                delay(1500)
            }
        }
    }

    val tabs = listOf("General", "Files", "Peers", "Trackers", "Log").filter { it in had }
    val shown = if (tab in tabs) tab else "General"

    ModalBottomSheet(
        onDismissRequest = onClose,
        sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true),
        containerColor = MaterialTheme.colorScheme.surface,
    ) {
        Column(Modifier.fillMaxWidth().fillMaxHeight().testTag("details")) {
            Row(Modifier.padding(start = 20.dp, end = 12.dp), verticalAlignment = Alignment.CenterVertically) {
                Text(
                    face?.name.orEmpty(),
                    Modifier.weight(1f).padding(end = 8.dp),
                    style = MaterialTheme.typography.titleMedium,
                    fontWeight = FontWeight.SemiBold,
                    maxLines = 2,
                    overflow = TextOverflow.Ellipsis,
                )
                RoundButton(Icons.Close, "Close", onClose)
            }
            Row(
                Modifier
                    .fillMaxWidth()
                    .horizontalScroll(rememberScrollState())
                    .selectableGroup()
                    .padding(horizontal = 12.dp, vertical = 8.dp),
                horizontalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                tabs.forEach { TabPill(it, it == shown) { tab = it } }
            }
            LazyColumn(
                Modifier.fillMaxWidth().weight(1f),
                contentPadding = PaddingValues(start = 12.dp, end = 12.dp, bottom = 24.dp),
                verticalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                if (trouble.isNotEmpty()) item { Note(trouble) }
                val now = more
                if (now == null) {
                    if (trouble.isEmpty()) item { Note("Loading…") }
                } else when (shown) {
                    "Files" -> {
                        if (now.files.isEmpty()) item { Note("The files were moved or deleted.") }
                        items(now.files) { file ->
                            // The one thing the app can open is a download as a whole.
                            val open = file.openable && now.files.size == 1
                            FileLine(file, if (open) ({ shelf.engine.open(id) }) else null)
                        }
                    }
                    "Peers" -> {
                        if (now.peers.isEmpty()) item { Note("No peers connected right now.") }
                        items(now.peers) { peer ->
                            Lines(
                                peer.address,
                                listOf(
                                    peer.client,
                                    peer.progress,
                                    if (peer.down.isEmpty()) "" else "↓ ${peer.down}",
                                    if (peer.up.isEmpty()) "" else "↑ ${peer.up}",
                                ).filter { it.isNotEmpty() }.joinToString("  ·  "),
                            )
                        }
                    }
                    "Trackers" -> items(now.trackers) { (url, state) -> Lines(url, state) }
                    "Log" -> item {
                        Panel {
                            SelectionContainer {
                                Text(now.log.joinToString("\n"), style = MaterialTheme.typography.bodySmall)
                            }
                        }
                    }
                    else -> item { General(now.general) }
                }
            }
        }
    }
}

@Composable
private fun TabPill(label: String, on: Boolean, onClick: () -> Unit) {
    val scheme = MaterialTheme.colorScheme
    Box(
        Modifier
            .heightIn(min = 44.dp)
            .clip(CircleShape)
            .background(if (on) scheme.onSurface else LocalHanami.current.soft)
            .selectable(selected = on, role = Role.Tab, onClick = onClick)
            .padding(horizontal = 18.dp),
        contentAlignment = Alignment.Center,
    ) {
        Text(label, color = if (on) scheme.surface else scheme.onSurface, style = MaterialTheme.typography.labelLarge)
    }
}

/** A soft pane lying on the sheet. */
@Composable
private fun Panel(onClick: (() -> Unit)? = null, content: @Composable () -> Unit) {
    var shape = Modifier.fillMaxWidth().clip(MaterialTheme.shapes.medium).background(LocalHanami.current.panel)
    if (onClick != null) shape = shape.clickable(role = Role.Button, onClick = onClick)
    Box(shape.padding(horizontal = 14.dp, vertical = 12.dp)) { content() }
}

@Composable
private fun Note(text: String) {
    Text(
        text,
        Modifier.padding(horizontal = 8.dp, vertical = 8.dp),
        color = MaterialTheme.colorScheme.onSurfaceVariant,
        style = MaterialTheme.typography.bodyMedium,
    )
}

@Composable
private fun Lines(first: String, second: String) {
    Panel {
        Column {
            Text(first, style = MaterialTheme.typography.bodyMedium)
            if (second.isNotEmpty()) {
                Text(
                    second,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                    style = MaterialTheme.typography.bodySmall,
                )
            }
        }
    }
}

@Composable
private fun General(lines: List<Pair<String, String>>) {
    Panel {
        SelectionContainer {
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                lines.forEach { (label, value) ->
                    Row {
                        Text(
                            label,
                            Modifier.width(108.dp).padding(end = 8.dp),
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                            style = MaterialTheme.typography.bodyMedium,
                        )
                        Text(value, Modifier.weight(1f), style = MaterialTheme.typography.bodyMedium)
                    }
                }
            }
        }
    }
}

@Composable
private fun FileLine(file: FileRow, onOpen: (() -> Unit)?) {
    Panel(onOpen) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Column(Modifier.weight(1f)) {
                Text(file.name, style = MaterialTheme.typography.bodyMedium)
                Text(
                    listOf(file.size, file.done).filter { it.isNotEmpty() }.joinToString("  ·  "),
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                    style = MaterialTheme.typography.bodySmall,
                )
            }
            if (onOpen != null) Icon(Icons.Open, contentDescription = "Open", Modifier.padding(start = 10.dp).size(20.dp))
        }
    }
}
