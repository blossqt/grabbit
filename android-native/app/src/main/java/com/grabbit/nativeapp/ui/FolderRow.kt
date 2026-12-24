package com.grabbit.nativeapp.ui

import android.content.ActivityNotFoundException
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.em
import androidx.compose.ui.unit.sp
import androidx.lifecycle.compose.LifecycleResumeEffect
import com.grabbit.nativeapp.engine.Engine
import com.grabbit.nativeapp.engine.EngineException
import com.grabbit.nativeapp.engine.Folder
import com.grabbit.nativeapp.engine.allFilesAccessIntent
import com.grabbit.nativeapp.engine.folder
import com.grabbit.nativeapp.engine.folderPath
import com.grabbit.nativeapp.engine.hasAllFilesAccess
import com.grabbit.nativeapp.engine.setFolder
import com.grabbit.nativeapp.engine.storagePermission
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock

/** Where downloads are saved: a tap opens Android's folder picker. */
@Composable
fun FolderRow(engine: Engine) {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    // So that the look on coming back does not overtake the folder just chosen.
    val turn = remember { Mutex() }
    var folder by remember { mutableStateOf<Folder?>(null) }
    var unknown by remember { mutableStateOf(false) }
    var failed by remember { mutableStateOf("") }
    var access by remember { mutableStateOf(true) }
    var resumed by remember { mutableIntStateOf(0) }

    // File access is given on a screen of Android's own: look again on the way back.
    LifecycleResumeEffect(engine) {
        access = hasAllFilesAccess()
        resumed++
        onPauseOrDispose {}
    }
    LaunchedEffect(engine, resumed) {
        turn.withLock {
            try {
                folder = engine.folder()
            } catch (_: EngineException) {
                // The demo has no downloader: the default's name will do.
                unknown = true
            }
        }
    }

    fun set(path: String) {
        failed = ""
        scope.launch {
            turn.withLock {
                try {
                    folder = engine.setFolder(path)
                } catch (e: EngineException) {
                    failed = "That did not change. ${e.message.orEmpty()}".trim()
                }
            }
        }
    }

    val picker = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocumentTree()) { tree ->
        if (tree != null) {          // null: the picker was closed
            val path = folderPath(tree)
            if (path == null) failed = "Choose a folder on the phone or its SD card." else set(path)
        }
    }
    val permission = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) {
        access = hasAllFilesAccess()
        resumed++
    }

    val dim = MaterialTheme.colorScheme.onSurfaceVariant
    Row(
        Modifier
            .testTag("folder")
            .fillMaxWidth()
            .heightIn(min = 52.dp)
            .clickable(role = Role.Button) {
                failed = ""
                try {
                    picker.launch(null)
                } catch (_: ActivityNotFoundException) {
                    failed = "This phone cannot show a folder picker."
                }
            }
            .padding(horizontal = 18.dp, vertical = 8.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        Column(Modifier.weight(1f)) {
            Text("Download folder", fontSize = 15.sp, lineHeight = 1.35.em)
            Text(
                folder?.name ?: if (unknown) "Download/Grabbit" else "…",
                Modifier.padding(top = 2.dp),
                color = dim,
                fontSize = 13.sp,
                lineHeight = 1.35.em,
            )
        }
        Icon(Icons.Forward, contentDescription = null, Modifier.size(17.dp), tint = dim)
    }

    val now = folder
    val blocked = now != null && !now.writable
    if (failed.isNotEmpty() || blocked || now?.isDefault == false) {
        Column(
            Modifier.padding(start = 18.dp, end = 18.dp, bottom = 8.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            if (failed.isNotEmpty()) {
                Text(
                    failed,
                    Modifier.semantics { liveRegion = LiveRegionMode.Polite },
                    color = MaterialTheme.colorScheme.error,
                    fontSize = 13.sp,
                )
            }
            if (blocked) {
                Text(
                    if (now?.isDefault == true) {
                        "Download/Grabbit cannot be written to. Downloads are saved in the folder above."
                    } else {
                        "The folder you chose cannot be written to. Downloads are saved in the folder above."
                    },
                    color = dim,
                    fontSize = 13.sp,
                    lineHeight = 1.35.em,
                )
                if (!access) {
                    SoftButton("Allow file access", {
                        val page = allFilesAccessIntent(context)
                        if (page != null) {
                            // A few phones have neither page; there is then nothing to open.
                            try {
                                context.startActivity(page)
                            } catch (_: ActivityNotFoundException) {
                            }
                        } else {
                            storagePermission()?.let { permission.launch(it) }
                        }
                    })
                }
            }
            if (now?.isDefault == false) SoftButton("Use the default", { set("") })
        }
    }
}
