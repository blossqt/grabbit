package com.grabbit.nativeapp.ui

import android.content.ClipboardManager
import android.content.Context
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.defaultMinSize
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.clickable
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TextField
import androidx.compose.material3.TextFieldDefaults
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.material3.ripple
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.grabbit.nativeapp.engine.linkIn
import kotlinx.coroutines.launch

const val HOME = 0
const val SEARCH = 1
const val DOWNLOADING = 2
const val SETTINGS = 3
const val TAB_COUNT = 4

/** Without the room for Android's own bar below it. */
val TabBarHeight = 66.dp

/** Home, search, the pink plus, what is downloading, settings. */
@Composable
fun TabBar(
    current: () -> Int,
    busy: () -> Int,
    onTab: (Int) -> Unit,
    onAdd: () -> Unit,
    modifier: Modifier = Modifier,
) {
    val colors = LocalHanami.current
    Row(
        modifier
            .fillMaxWidth()
            .navigationBarsPadding()
            .height(TabBarHeight)
            .padding(horizontal = 8.dp),
        horizontalArrangement = Arrangement.SpaceAround,
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Tab(Icons.Home, "Home", HOME, current, onTab)
        Tab(Icons.Search, "Search", SEARCH, current, onTab)
        Box(
            Modifier
                .size(48.dp)
                .clip(CircleShape)
                .background(colors.accent)
                .clickable(role = Role.Button, onClick = onAdd)
                .testTag("add")
                .semantics { contentDescription = "Add a link" },
            contentAlignment = Alignment.Center,
        ) { Icon(Icons.Plus, contentDescription = null, Modifier.size(26.dp), tint = colors.onAccent) }
        Tab(Icons.Download, "Downloading", DOWNLOADING, current, onTab, busy)
        Tab(Icons.Settings, "Settings", SETTINGS, current, onTab)
    }
}

@Composable
private fun Tab(
    icon: ImageVector,
    name: String,
    tab: Int,
    current: () -> Int,
    onTab: (Int) -> Unit,
    count: () -> Int = { 0 },
) {
    val scheme = MaterialTheme.colorScheme
    val on = current() == tab
    val number = count()
    Box(
        Modifier
            .size(56.dp)
            .selectable(
                selected = on,
                interactionSource = remember { MutableInteractionSource() },
                indication = ripple(bounded = false, radius = 28.dp),
                role = Role.Tab,
            ) { onTab(tab) }
            .testTag("tab:$tab")
            .semantics { contentDescription = if (number > 0) "$name, $number" else name },
        contentAlignment = Alignment.Center,
    ) {
        Icon(
            icon,
            contentDescription = null,
            Modifier.size(26.dp),
            tint = if (on) scheme.onSurface else scheme.onSurfaceVariant.copy(alpha = 0.75f),
        )
        if (number > 0) {
            Box(
                Modifier
                    .align(Alignment.Center)
                    .offset(x = 13.dp, y = (-12).dp)
                    .defaultMinSize(minWidth = 17.dp, minHeight = 17.dp)
                    .clip(CircleShape)
                    .background(scheme.primary)
                    .padding(horizontal = 4.dp)
                    .clearAndSetSemantics {}, // in the tab's own description
                contentAlignment = Alignment.Center,
            ) {
                Text(
                    if (number > 99) "99+" else "$number",
                    color = if (LocalHanami.current.dark) scheme.surface else Color.White,
                    fontSize = 11.sp,
                    lineHeight = 13.sp,
                    fontWeight = FontWeight.Bold,
                )
            }
        }
    }
}

/** Over the top of the page while something is ticked. shown is what "Select all" means here. */
@Composable
fun SelectionBar(shelf: Shelf, shown: List<String>, modifier: Modifier = Modifier) {
    val selected = shelf.selection
    val everything = shown.isNotEmpty() && shown.all { it in selected }
    Row(
        modifier
            .fillMaxWidth()
            .background(LocalHanami.current.panel)
            .statusBarsPadding()
            .heightIn(min = 60.dp)
            .padding(horizontal = 4.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        IconButton(onClick = { shelf.select(emptyList()) }) {
            Icon(Icons.Close, contentDescription = "Stop selecting")
        }
        Text(
            "${selected.size} selected",
            Modifier.weight(1f).padding(start = 4.dp),
            style = MaterialTheme.typography.titleMedium,
            fontWeight = FontWeight.SemiBold,
            maxLines = 1,
            overflow = TextOverflow.Ellipsis,
        )
        TextButton(onClick = { shelf.select(if (everything) emptyList() else shown) }) {
            Text(if (everything) "Deselect" else "Select all")
        }
        IconButton(onClick = {
            val ready = selected.filter { shelf.download(it)?.finished == true }
            // Nothing ready: the engine says why.
            shelf.engine.share(ready.ifEmpty { selected })
            if (ready.isNotEmpty()) shelf.select(emptyList())
        }) { Icon(Icons.Share, contentDescription = "Share selected") }
        IconButton(onClick = { shelf.askToRemove(selected) }) {
            Icon(Icons.Trash, contentDescription = "Remove selected")
        }
    }
}

/** Where a link is pasted. One that was just copied is already there. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun AddSheet(text: () -> String, onText: (String) -> Unit, onSubmit: (String) -> Unit, onGone: () -> Unit) {
    val context = LocalContext.current
    val sheet = rememberModalBottomSheetState(skipPartiallyExpanded = true)
    val scope = rememberCoroutineScope()
    val focus = remember { FocusRequester() }

    fun copied(): String {
        val clipboard = context.getSystemService(Context.CLIPBOARD_SERVICE) as ClipboardManager
        val clip = clipboard.primaryClip?.takeIf { it.itemCount > 0 } ?: return ""
        return clip.getItemAt(0).coerceToText(context).toString().trim()
    }
    fun submit() {
        val link = text().trim()
        if (link.isEmpty()) return
        scope.launch {
            sheet.hide()
            onGone()
            onSubmit(link)
        }
    }
    LaunchedEffect(Unit) {
        if (text().isBlank()) linkIn(copied())?.let(onText)
        // With a link already in, the button is what is wanted next, not the keyboard.
        if (text().isBlank()) focus.requestFocus()
    }

    ModalBottomSheet(
        onDismissRequest = onGone,
        sheetState = sheet,
        containerColor = LocalHanami.current.panel,
    ) {
        Column(
            Modifier
                .fillMaxWidth()
                .imePadding()
                .verticalScroll(rememberScrollState())
                .padding(start = 20.dp, end = 20.dp, bottom = 20.dp),
            verticalArrangement = Arrangement.spacedBy(16.dp),
        ) {
            GroupTitle("Add a link")
            TextField(
                value = text(),
                onValueChange = onText,
                modifier = Modifier.fillMaxWidth().focusRequester(focus).testTag("link"),
                placeholder = { Text("Paste a link", maxLines = 1) },
                singleLine = true,
                shape = CircleShape,
                keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Uri, imeAction = ImeAction.Go),
                keyboardActions = KeyboardActions(onGo = { submit() }),
                trailingIcon = {
                    if (text().isEmpty()) {
                        IconButton(onClick = { copied().let { if (it.isNotEmpty()) onText(it) } }) {
                            Icon(Icons.Paste, contentDescription = "Paste")
                        }
                    } else {
                        IconButton(onClick = {
                            onText("")
                            focus.requestFocus()
                        }) { Icon(Icons.Close, contentDescription = "Clear") }
                    }
                },
                colors = TextFieldDefaults.colors(
                    focusedContainerColor = LocalHanami.current.soft,
                    unfocusedContainerColor = LocalHanami.current.soft,
                    focusedIndicatorColor = Color.Transparent,
                    unfocusedIndicatorColor = Color.Transparent,
                ),
            )
            PinkButton("Continue", ::submit, Modifier.fillMaxWidth().testTag("continue"), enabled = text().isNotBlank())
        }
    }
}

/** On the home page until it is answered. */
@Composable
fun FilesCard(onSettings: () -> Unit, onDismiss: () -> Unit, modifier: Modifier = Modifier) {
    Column(
        modifier
            .fillMaxWidth()
            .padding(horizontal = 12.dp, vertical = 6.dp)
            .clip(MaterialTheme.shapes.large)
            .background(LocalHanami.current.panel)
            .padding(start = 16.dp, top = 14.dp, end = 8.dp, bottom = 4.dp),
    ) {
        GroupTitle("Where downloads go")
        Text(
            "Without file access, downloads are saved in the app's own folder, which the " +
                "Downloads app does not show.",
            Modifier.padding(top = 4.dp, end = 8.dp),
            color = MaterialTheme.colorScheme.onSurfaceVariant,
            style = MaterialTheme.typography.bodyMedium,
        )
        Row(Modifier.align(Alignment.End)) {
            TextButton(onClick = onDismiss) { Text("Not now") }
            TextButton(onClick = onSettings) { Text("Open settings") }
        }
    }
}

/** The same question and words as the Kivy app. */
@Composable
fun RemoveQuestion(shelf: Shelf) {
    val doomed = shelf.removing.value
    if (doomed.isEmpty()) return
    val names = doomed.mapNotNull { shelf.face(it).value?.name }
    val left = doomed.any { shelf.download(it) != null }
    LaunchedEffect(left) { if (!left) shelf.removing.value = ArrayList() }

    fun finish(deleteFiles: Boolean) {
        shelf.engine.remove(doomed.toList(), deleteFiles)
        shelf.removing.value = ArrayList()
        shelf.select(emptyList())
    }
    val one = names.size == 1
    val about = names.take(3).joinToString("\n") + if (names.size > 3) "\nand ${names.size - 3} more" else ""
    AlertDialog(
        onDismissRequest = { shelf.removing.value = ArrayList() },
        containerColor = LocalHanami.current.panel,
        title = { Text(if (one) "Remove this download?" else "Remove ${names.size} downloads?") },
        text = { Text(about, maxLines = 6, overflow = TextOverflow.Ellipsis) },
        dismissButton = {
            TextButton(onClick = { shelf.removing.value = ArrayList() }) { Text("Cancel") }
            TextButton(onClick = { finish(false) }) { Text(if (one) "Keep the file" else "Keep the files") }
        },
        confirmButton = {
            TextButton(onClick = { finish(true) }) {
                Text(if (one) "Delete it too" else "Delete them too", color = MaterialTheme.colorScheme.error)
            }
        },
    )
}
