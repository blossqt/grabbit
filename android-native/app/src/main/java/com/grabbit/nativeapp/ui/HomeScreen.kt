package com.grabbit.nativeapp.ui

import android.content.ClipboardManager
import android.content.Context
import androidx.activity.compose.BackHandler
import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.WindowInsetsSides
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.only
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawing
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.windowInsetsPadding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.OutlinedTextFieldDefaults
import androidx.compose.material3.Scaffold
import androidx.compose.material3.SnackbarDuration
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.MutableState
import androidx.compose.runtime.derivedStateOf
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.runtime.structuralEqualityPolicy
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalFocusManager
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.grabbit.nativeapp.engine.Download
import com.grabbit.nativeapp.engine.Engine
import com.grabbit.nativeapp.engine.Home
import com.grabbit.nativeapp.engine.Kind
import com.grabbit.nativeapp.engine.Link
import com.grabbit.nativeapp.engine.State
import kotlinx.coroutines.launch

private val StatusFilters = listOf(
    "all" to "All", "downloading" to "Downloading", "seeding" to "Seeding",
    "completed" to "Completed", "paused" to "Paused", "error" to "Errored",
)
private val KindFilters = listOf(
    "all" to "Everything", "torrent" to "Torrents", "video" to "Videos",
    "image" to "Photos", "file" to "Files",
)
private val Busy = setOf(State.DOWNLOADING, State.QUEUED, State.METADATA, State.EXTRACTING, State.PROCESSING)

/** The desktop sidebar's two filters, as main.py applies them. */
fun matches(download: Download, status: String, kind: String): Boolean {
    val statusFits = when (status) {
        "downloading" -> download.state in Busy
        "seeding" -> download.state == State.SEEDING
        "completed" -> download.state == State.COMPLETED
        "paused" -> download.state == State.PAUSED
        "error" -> download.state == State.ERROR
        else -> true
    }
    val kindFits = when (kind) {
        "torrent" -> download.isTorrent
        "video" -> download.kind == Kind.VIDEO
        "image" -> download.kind == Kind.PHOTO
        "file" -> download.kind == Kind.FILE
        else -> true
    }
    return statusFits && kindFits
}

/**
 * The list and everything round it. home is a lambda so that each part reads only what it
 * shows, and only composes again when that changes.
 */
@OptIn(ExperimentalFoundationApi::class)
@Composable
fun HomeScreen(
    home: () -> Home,
    engine: Engine,
    linkText: () -> String,
    onLinkText: (String) -> Unit,
    onSubmitLink: (String) -> Unit,
    modifier: Modifier = Modifier,
    showFilesCard: Boolean = false,
    onFilesSettings: () -> Unit = {},
    onFilesDismiss: () -> Unit = {},
    initialSelection: List<String> = emptyList(),
    covered: Boolean = false,
) {
    val status = rememberSaveable { mutableStateOf("all") }
    val kind = rememberSaveable { mutableStateOf("all") }
    val picked = rememberSaveable { mutableStateOf(ArrayList(initialSelection)) }
    val removing = rememberSaveable { mutableStateOf(ArrayList<String>()) }

    val byId = remember(home) { derivedStateOf { home().downloads.associateBy { it.id } } }
    val visible = remember(home) {
        derivedStateOf(structuralEqualityPolicy()) {
            home().downloads
                .filter { matches(it, status.value, kind.value) }
                .sortedByDescending { it.addedAt }
                .map { it.id }
        }
    }
    // Only what is on show stays picked: a button must never act on something out of sight.
    val selection = remember(home) {
        derivedStateOf(structuralEqualityPolicy()) {
            val shown = visible.value.toHashSet()
            picked.value.filterTo(LinkedHashSet()) { it in shown }
        }
    }
    val selected = selection.value
    val selecting = selected.isNotEmpty()
    LaunchedEffect(selected) {
        if (picked.value.size != selected.size) picked.value = ArrayList(selected)
    }
    BackHandler(enabled = selecting) { picked.value = ArrayList() }

    val snackbar = remember { SnackbarHostState() }
    val scope = rememberCoroutineScope()
    // The newest words replace what is showing rather than waiting behind it.
    suspend fun say(text: String, duration: SnackbarDuration) {
        snackbar.currentSnackbarData?.dismiss()
        snackbar.showSnackbar(text, duration = duration)
    }
    val message by remember(home) { derivedStateOf { home().message } }
    // Saved, so that a rotation does not say the same thing twice.
    val said = rememberSaveable { mutableStateOf("") }
    // Held while the link page covers this screen, and so the snackbar.
    LaunchedEffect(message?.number, covered) {
        val current = message ?: return@LaunchedEffect
        if (covered) return@LaunchedEffect
        val key = "${current.number}:${current.text}"
        if (said.value != key) {
            said.value = key
            say(current.text, if (current.isError) SnackbarDuration.Long else SnackbarDuration.Short)
        }
        engine.dismissMessage(current.number)
    }

    val list = rememberLazyListState()
    val starting = remember(home) { derivedStateOf { home().link == Link.STARTING } }

    val actions = remember(engine, byId) {
        fun flip(id: String) {
            picked.value = ArrayList(if (id in picked.value) picked.value - id else picked.value + id)
        }
        fun idle(download: Download) = download.state == State.PAUSED || download.state == State.ERROR
        CardActions(
            tap = { id ->
                val download = byId.value[id]
                when {
                    selection.value.isNotEmpty() -> flip(id)
                    download == null -> Unit
                    download.finished -> engine.open(id)
                    idle(download) -> engine.resume(listOf(id))
                    else -> Unit
                }
            },
            longPress = ::flip,
            toggle = { id ->
                val download = byId.value[id]
                if (download != null) {
                    if (idle(download)) engine.resume(listOf(id)) else engine.pause(listOf(id))
                }
            },
            share = { id -> engine.share(listOf(id)) },
            remove = { id -> removing.value = arrayListOf(id) },
        )
    }

    Scaffold(
        modifier.windowInsetsPadding(WindowInsets.safeDrawing.only(WindowInsetsSides.Horizontal)),
        topBar = {
            if (selecting) {
                SelectionBar(
                    count = selected.size,
                    everything = visible.value.all { it in selected },
                    onClose = { picked.value = ArrayList() },
                    onSelectAll = {
                        picked.value = if (visible.value.all { it in selection.value }) ArrayList()
                        else ArrayList(visible.value)
                    },
                    onShare = {
                        val ready = selection.value.filter { byId.value[it]?.finished == true }
                        if (ready.isEmpty()) {
                            scope.launch { say("Only a finished download can be shared", SnackbarDuration.Short) }
                        } else {
                            engine.share(ready)
                            picked.value = ArrayList()
                        }
                    },
                    onRemove = { removing.value = ArrayList(selection.value) },
                )
            } else {
                TitleBar(home)
            }
        },
        snackbarHost = { SnackbarHost(snackbar) },
    ) { inner ->
        // Top padding outside the list, so the filters stick below the title and not under it.
        LazyColumn(
            Modifier.fillMaxSize().padding(top = inner.calculateTopPadding()).testTag("list"),
            state = list,
            contentPadding = PaddingValues(bottom = inner.calculateBottomPadding() + 12.dp),
        ) {
            item(key = "add", contentType = "add") {
                LinkRow(linkText, onLinkText, onSubmitLink)
            }
            if (showFilesCard) {
                item(key = "files", contentType = "files") {
                    FilesCard(onFilesSettings, onFilesDismiss, Modifier.animateItem())
                }
            }
            stickyHeader(key = "filters", contentType = "filters") {
                Filters(home, status, kind, onPicked = {
                    // Scrolled down: the new list starts from its top, under the chips.
                    val header = if (showFilesCard) 2 else 1
                    if (list.firstVisibleItemIndex >= header) list.requestScrollToItem(header)
                })
            }
            item(key = "note", contentType = "note") { EngineNote(home) }
            val filtered = status.value != "all" || kind.value != "all"
            // Not while starting: the list may simply not have arrived yet.
            if (visible.value.isEmpty() && (filtered || !starting.value)) {
                item(key = "empty", contentType = "empty") {
                    EmptyState(
                        filtered = filtered,
                        modifier = Modifier.fillParentMaxHeight(0.6f),
                    )
                }
            }
            items(visible.value, key = { it }, contentType = { "download" }) { id ->
                val face = remember(id, byId) {
                    var last: CardFace? = null // kept while a removed card fades out
                    derivedStateOf { byId.value[id]?.face()?.also { last = it } ?: last }
                }
                val line = remember(id, byId) {
                    derivedStateOf { byId.value[id]?.let(::detailLine).orEmpty() }
                }
                val isPicked = remember(id, selection) { derivedStateOf { id in selection.value } }
                val progress = remember(id, byId) { { byId.value[id]?.progress ?: 0f } }
                face.value?.let {
                    DownloadCard(
                        face = it,
                        selecting = selecting,
                        selected = isPicked.value,
                        detail = { line.value },
                        progress = progress,
                        actions = actions,
                        modifier = Modifier.animateItem().padding(horizontal = 12.dp, vertical = 4.dp),
                    )
                }
            }
        }
    }

    val doomed = removing.value
    if (doomed.isNotEmpty()) {
        val names = doomed.mapNotNull { byId.value[it]?.name }
        if (names.isEmpty()) {
            LaunchedEffect(doomed) { removing.value = ArrayList() }
        } else {
            fun finish(deleteFiles: Boolean) {
                engine.remove(doomed.toList(), deleteFiles)
                removing.value = ArrayList()
                picked.value = ArrayList()
            }
            RemoveDialog(
                names,
                onCancel = { removing.value = ArrayList() },
                onKeep = { finish(false) },
                onDelete = { finish(true) },
            )
        }
    }
}

@Composable
private fun TitleBar(home: () -> Home) {
    Row(
        Modifier
            .fillMaxWidth()
            .background(MaterialTheme.colorScheme.surface)
            .statusBarsPadding()
            .height(64.dp)
            .padding(horizontal = 16.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Text("Grabbit", style = TextStyle(fontFamily = TitleFont, fontSize = 26.sp), maxLines = 1)
        Speeds(home, Modifier.weight(1f).padding(start = 12.dp))
    }
}

@Composable
private fun Speeds(home: () -> Home, modifier: Modifier) {
    val words by remember(home) {
        derivedStateOf {
            val now = home()
            "↓ ${humanSpeed(now.downSpeed).ifEmpty { "0 B/s" }}   " +
                "↑ ${humanSpeed(now.upSpeed).ifEmpty { "0 B/s" }}"
        }
    }
    Text(
        words,
        modifier,
        color = MaterialTheme.colorScheme.onSurfaceVariant,
        style = MaterialTheme.typography.labelMedium,
        textAlign = TextAlign.End,
        maxLines = 1,
        overflow = TextOverflow.Ellipsis,
    )
}

@Composable
private fun SelectionBar(
    count: Int,
    everything: Boolean,
    onClose: () -> Unit,
    onSelectAll: () -> Unit,
    onShare: () -> Unit,
    onRemove: () -> Unit,
) {
    Row(
        Modifier
            .fillMaxWidth()
            .background(MaterialTheme.colorScheme.secondaryContainer)
            .statusBarsPadding()
            .height(64.dp)
            .padding(horizontal = 4.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        IconButton(onClick = onClose) { Icon(Icons.Close, contentDescription = "Stop selecting") }
        Text(
            "$count selected",
            Modifier.weight(1f).padding(start = 4.dp),
            style = TextStyle(fontFamily = TitleFont, fontSize = 22.sp),
            maxLines = 1,
            overflow = TextOverflow.Ellipsis,
        )
        TextButton(onClick = onSelectAll) { Text(if (everything) "Deselect" else "Select all") }
        IconButton(onClick = onShare) { Icon(Icons.Share, contentDescription = "Share selected") }
        IconButton(onClick = onRemove) { Icon(Icons.Trash, contentDescription = "Remove selected") }
    }
}

@Composable
private fun LinkRow(linkText: () -> String, onLinkText: (String) -> Unit, onSubmit: (String) -> Unit) {
    val context = LocalContext.current
    val focus = LocalFocusManager.current
    val scheme = MaterialTheme.colorScheme
    fun submit() {
        val text = linkText().trim()
        if (text.isNotEmpty()) {
            focus.clearFocus()
            onSubmit(text)
        }
    }
    Row(
        Modifier.fillMaxWidth().padding(horizontal = 12.dp, vertical = 4.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        OutlinedTextField(
            value = linkText(),
            onValueChange = onLinkText,
            modifier = Modifier.weight(1f).testTag("link"),
            placeholder = { Text("Paste a link", maxLines = 1) },
            singleLine = true,
            shape = MaterialTheme.shapes.medium,
            keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Uri, imeAction = ImeAction.Go),
            keyboardActions = KeyboardActions(onGo = { submit() }),
            trailingIcon = {
                IconButton(onClick = {
                    val clipboard = context.getSystemService(Context.CLIPBOARD_SERVICE) as ClipboardManager
                    val clip = clipboard.primaryClip
                    if (clip != null && clip.itemCount > 0) {
                        val text = clip.getItemAt(0).coerceToText(context).toString().trim()
                        if (text.isNotEmpty()) onLinkText(text)
                    }
                }) { Icon(Icons.Paste, contentDescription = "Paste") }
            },
            colors = OutlinedTextFieldDefaults.colors(
                focusedContainerColor = scheme.surfaceContainer,
                unfocusedContainerColor = scheme.surfaceContainer,
                unfocusedBorderColor = LocalHanami.current.panelEdge,
            ),
        )
        PinkButton("Download", ::submit, Modifier.height(56.dp))
    }
}

@Composable
private fun FilesCard(onSettings: () -> Unit, onDismiss: () -> Unit, modifier: Modifier) {
    val shape = MaterialTheme.shapes.medium
    Column(
        modifier
            .fillMaxWidth()
            .padding(horizontal = 12.dp, vertical = 4.dp)
            .clip(shape)
            .background(MaterialTheme.colorScheme.surfaceContainer)
            .border(1.dp, LocalHanami.current.panelEdge, shape)
            .padding(start = 16.dp, top = 12.dp, end = 8.dp, bottom = 4.dp),
    ) {
        Text("Where downloads go", style = MaterialTheme.typography.titleSmall)
        Text(
            "Without file access, downloads are saved in the app's own folder, which the " +
                "Downloads app does not show.",
            Modifier.padding(top = 4.dp, end = 8.dp),
            color = MaterialTheme.colorScheme.onSurfaceVariant,
            style = MaterialTheme.typography.bodySmall,
        )
        Row(Modifier.align(Alignment.End)) {
            TextButton(onClick = onDismiss) { Text("Not now") }
            TextButton(onClick = onSettings) { Text("Open settings") }
        }
    }
}

@Composable
private fun Filters(
    home: () -> Home,
    status: MutableState<String>,
    kind: MutableState<String>,
    onPicked: () -> Unit,
) {
    val counts by remember(home) {
        derivedStateOf(structuralEqualityPolicy()) {
            val downloads = home().downloads
            StatusFilters.map { (key, _) -> downloads.count { matches(it, key, kind.value) } }
        }
    }
    Row(
        Modifier
            .fillMaxWidth()
            .background(MaterialTheme.colorScheme.surface)
            .horizontalScroll(rememberScrollState())
            .padding(horizontal = 12.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        StatusFilters.forEachIndexed { index, (key, label) ->
            val count = counts[index]
            HanamiChip(
                if (count > 0) "$label  $count" else label,
                selected = status.value == key,
                onClick = {
                    status.value = key
                    onPicked()
                },
                modifier = Modifier.testTag("status:$key"),
            )
        }
        Box(Modifier.width(1.dp).height(24.dp).background(MaterialTheme.colorScheme.outlineVariant))
        KindFilters.forEach { (key, label) ->
            HanamiChip(
                label,
                selected = kind.value == key,
                onClick = {
                    kind.value = key
                    onPicked()
                },
                modifier = Modifier.testTag("kind:$key"),
            )
        }
    }
}

/** Says when the downloader is not simply running. Nothing at all otherwise. */
@Composable
private fun EngineNote(home: () -> Home) {
    val note by remember(home) {
        derivedStateOf {
            val now = home()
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
            Modifier.padding(horizontal = 16.dp, vertical = 4.dp),
            color = MaterialTheme.colorScheme.onSurfaceVariant,
            style = MaterialTheme.typography.bodySmall,
        )
    }
}

@Composable
private fun EmptyState(filtered: Boolean, modifier: Modifier) {
    Column(
        modifier.fillMaxWidth().padding(horizontal = 40.dp),
        horizontalAlignment = Alignment.CenterHorizontally,
        verticalArrangement = Arrangement.Center,
    ) {
        Icon(
            Icons.Download,
            contentDescription = null,
            Modifier.size(56.dp),
            tint = MaterialTheme.colorScheme.primary,
        )
        Spacer(Modifier.height(16.dp))
        Text(
            if (filtered) "Nothing here" else "Nothing to download yet",
            style = TextStyle(fontFamily = TitleFont, fontSize = 22.sp),
            textAlign = TextAlign.Center,
        )
        Spacer(Modifier.height(8.dp))
        Text(
            if (filtered) "No download matches these filters."
            else "Paste a link above, or share one to Grabbit from another app.",
            color = MaterialTheme.colorScheme.onSurfaceVariant,
            style = MaterialTheme.typography.bodyMedium,
            textAlign = TextAlign.Center,
        )
    }
}

/** The same question and words as the Kivy app. */
@Composable
private fun RemoveDialog(names: List<String>, onCancel: () -> Unit, onKeep: () -> Unit, onDelete: () -> Unit) {
    val one = names.size == 1
    val about = if (one) names[0] else {
        names.take(3).joinToString("\n") + if (names.size > 3) "\nand ${names.size - 3} more" else ""
    }
    AlertDialog(
        onDismissRequest = onCancel,
        title = {
            Text(
                if (one) "Remove this download?" else "Remove ${names.size} downloads?",
                style = TextStyle(fontFamily = TitleFont, fontSize = 24.sp),
            )
        },
        text = { Text(about, maxLines = 6, overflow = TextOverflow.Ellipsis) },
        dismissButton = {
            TextButton(onClick = onCancel) { Text("Cancel") }
            TextButton(onClick = onKeep) { Text(if (one) "Keep the file" else "Keep the files") }
        },
        confirmButton = {
            TextButton(onClick = onDelete) {
                Text(if (one) "Delete it too" else "Delete them too", color = MaterialTheme.colorScheme.error)
            }
        },
    )
}
