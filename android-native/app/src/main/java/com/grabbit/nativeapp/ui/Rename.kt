package com.grabbit.nativeapp.ui

import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TextField
import androidx.compose.material3.TextFieldDefaults
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.derivedStateOf
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.unit.dp
import com.grabbit.nativeapp.engine.EngineException
import com.grabbit.nativeapp.engine.Link
import kotlinx.coroutines.launch
import org.json.JSONArray
import org.json.JSONObject

/** A new name for a finished download's one file. The extension stays as it is. */
@Composable
fun RenameDialog(shelf: Shelf, id: String, onClose: () -> Unit) {
    val gone by remember(shelf, id) {
        derivedStateOf { shelf.now.link != Link.STARTING && shelf.download(id) == null }
    }
    LaunchedEffect(gone) { if (gone) onClose() }

    // null until the file's own name has come: a download's name may differ from it.
    var stem by rememberSaveable { mutableStateOf<String?>(null) }
    var extension by rememberSaveable { mutableStateOf("") }
    var trouble by remember { mutableStateOf("") }
    var busy by remember { mutableStateOf(false) }
    val scope = rememberCoroutineScope()

    LaunchedEffect(id) {
        if (stem != null) return@LaunchedEffect
        try {
            val files = shelf.engine.ask("files", JSONObject().put("task", id)) as? JSONArray
                ?: throw EngineException("The downloader's answer made no sense")
            when (files.length()) {
                0 -> trouble = "The file was moved or deleted"
                1 -> {
                    val name = files.optString(0).substringAfterLast('/')
                    // As Python splits it: leading dots are not an extension.
                    val dot = name.lastIndexOf('.')
                    val cut = if (dot > 0 && name.take(dot).any { it != '.' }) dot else name.length
                    extension = name.substring(cut)
                    stem = name.take(cut)
                }
                else -> trouble = "Only a download with one file can be renamed"
            }
        } catch (e: EngineException) {
            trouble = e.message.orEmpty()
        }
    }

    fun rename() {
        val typed = stem?.trim()
        if (busy || typed.isNullOrEmpty()) return
        busy = true
        scope.launch {
            try {
                shelf.engine.ask("rename", JSONObject().put("task", id).put("name", typed + extension))
                onClose()
            } catch (e: EngineException) {
                trouble = e.message.orEmpty()
            } finally {
                busy = false
            }
        }
    }

    val soft = LocalHanami.current.soft
    AlertDialog(
        onDismissRequest = onClose,
        containerColor = LocalHanami.current.panel,
        title = { Text("Rename") },
        text = {
            Column {
                stem?.let { typed ->
                    TextField(
                        value = typed,
                        onValueChange = {
                            stem = it
                            trouble = ""
                        },
                        modifier = Modifier.fillMaxWidth().testTag("rename"),
                        suffix = { Text(extension) },
                        maxLines = 4,
                        shape = MaterialTheme.shapes.medium,
                        colors = TextFieldDefaults.colors(
                            focusedContainerColor = soft,
                            unfocusedContainerColor = soft,
                            focusedIndicatorColor = Color.Transparent,
                            unfocusedIndicatorColor = Color.Transparent,
                        ),
                    )
                }
                if (trouble.isNotEmpty()) {
                    Text(
                        trouble,
                        Modifier.padding(top = 8.dp),
                        color = MaterialTheme.colorScheme.error,
                        style = MaterialTheme.typography.bodyMedium,
                    )
                }
            }
        },
        dismissButton = { TextButton(onClick = onClose) { Text("Cancel") } },
        confirmButton = {
            TextButton(onClick = ::rename, enabled = !busy && !stem.isNullOrBlank()) { Text("Rename") }
        },
    )
}
