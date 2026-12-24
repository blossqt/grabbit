package com.grabbit.nativeapp.engine

import android.net.Uri
import android.provider.DocumentsContract
import org.json.JSONObject

/*
 * The folder downloads are saved in: PROTOCOL.md's `folder` and `set_folder`.
 */

/** name is where saves go now, which is not the chosen folder while that cannot be written. */
data class Folder(val name: String, val isDefault: Boolean, val writable: Boolean)

suspend fun Engine.folder(): Folder = folderOf(ask("folder"))

/** "" for the default. */
suspend fun Engine.setFolder(path: String): Folder =
    folderOf(ask("set_folder", JSONObject().put("path", path)))

private fun folderOf(answer: Any?): Folder {
    val found = answer as? JSONObject ?: throw EngineException("The downloader's answer made no sense")
    return Folder(found.optString("name"), found.optBoolean("default", true), found.optBoolean("writable", true))
}

private val CardVolume = Regex("[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}")

/**
 * The picker's answer as a path, which aria2 and yt-dlp need. Only the phone's storage and SD cards
 * have one: null for anything else, such as a cloud drive.
 */
fun folderPath(tree: Uri): String? {
    if (tree.authority != "com.android.externalstorage.documents") return null
    val id = DocumentsContract.getTreeDocumentId(tree)
    val volume = id.substringBefore(':')
    val root = when {
        volume == "primary" -> "/storage/emulated/0"
        CardVolume.matches(volume) -> "/storage/$volume"
        else -> return null
    }
    val inside = id.substringAfter(':', "").trim('/')
    return if (inside.isEmpty()) root else "$root/$inside"
}
