package com.grabbit.nativeapp.engine

import android.content.Context
import android.content.Intent
import android.net.Uri
import android.provider.OpenableColumns
import android.util.Log
import androidx.core.content.IntentCompat
import java.io.File
import java.io.IOException
import java.util.Locale

private const val TAG = "GrabbitIncoming"
// Far more than any torrent: what is bigger than this is not one.
private const val LIMIT = 32L shl 20
private const val TORRENT = "application/x-bittorrent"

// android/main.py's LINK_IN_TEXT. \p{Z} because Java's \s alone misses the
// non-breaking and other wide spaces that Python's counts.
private val LINK_IN_TEXT = Regex("(?:https?://|magnet:\\?)[^\\s\\p{Z}]+")

/** The first link in some shared text, or null. */
fun linkIn(text: String): String? = LINK_IN_TEXT.find(text)?.value

/**
 * What another app sent: a link, or the path of a copy of a torrent file - both
 * go to Engine.read. Null when there is nothing. The intent is emptied, so
 * coming back to the app does not bring the same link again. Call from
 * onCreate and onNewIntent.
 */
fun linkFrom(context: Context, intent: Intent?): String? {
    if (intent == null) return null
    // Reopened from the recent apps, Android hands the old intent over again.
    if (intent.flags and Intent.FLAG_ACTIVITY_LAUNCHED_FROM_HISTORY != 0) return null
    return try {
        val action = intent.action
        if (action != Intent.ACTION_SEND && action != Intent.ACTION_VIEW) return null
        val found = if (action == Intent.ACTION_VIEW) {
            val data = intent.data
            if (data == null) null else when (data.scheme?.lowercase(Locale.ROOT)) {
                null -> null
                "content", "file" -> copyTorrent(context, data)
                else -> data.toString()
            }
        } else {
            val text = intent.getCharSequenceExtra(Intent.EXTRA_TEXT)?.toString().orEmpty()
            val stream = IntentCompat.getParcelableExtra(intent, Intent.EXTRA_STREAM, Uri::class.java)
            // Some apps attach a preview picture beside the link: the link wins.
            val link = if (intent.type == TORRENT) null else linkIn(text)
            link ?: stream?.let { copyTorrent(context, it) } ?: text.trim()
        }
        intent.action = Intent.ACTION_MAIN
        intent.removeExtra(Intent.EXTRA_TEXT)
        intent.removeExtra(Intent.EXTRA_STREAM)
        intent.data = null
        found?.takeIf { it.isNotEmpty() }
    } catch (e: RuntimeException) {
        Log.w(TAG, "could not take what was sent", e)
        null
    }
}

/** A readable address is not a path: copy it where the link reader can open it. */
private fun copyTorrent(context: Context, uri: Uri): String? {
    when (uri.scheme) {
        "content" -> if (uri.authority == context.packageName + ".files") return null
        // Another app must not have us read our own private files.
        "file" -> {
            val path = File(uri.path ?: return null).canonicalPath
            if (path.startsWith(context.filesDir.canonicalFile.parentFile?.path + "/")) return null
        }
        else -> return null
    }
    var copy: File? = null
    return try {
        val folder = File(context.cacheDir, "received")
        folder.mkdirs()
        val target = File(folder, nameOf(context, uri))
        copy = target
        val input = context.contentResolver.openInputStream(uri) ?: return null
        input.use { from ->
            target.outputStream().use { to ->
                val buffer = ByteArray(1 shl 16)
                var total = 0L
                while (true) {
                    val count = from.read(buffer)
                    if (count < 0) break
                    total += count
                    if (total > LIMIT) throw IOException("far too big for a torrent")
                    to.write(buffer, 0, count)
                }
            }
        }
        target.absolutePath
    } catch (e: Exception) {
        Log.w(TAG, "could not read the file handed over", e)
        copy?.delete()
        null
    }
}

/** Its name as the sender gives it, safe for a file, ending in .torrent. */
private fun nameOf(context: Context, uri: Uri): String {
    var name: String? = null
    if (uri.scheme == "content") {
        try {
            context.contentResolver.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME), null, null, null)?.use {
                if (it.moveToFirst()) name = it.getString(0)
            }
        } catch (e: RuntimeException) {
            Log.w(TAG, "the file handed over has no name", e)
        }
    }
    val given = name?.takeIf { it.isNotEmpty() } ?: uri.lastPathSegment?.takeIf { it.isNotEmpty() } ?: "received"
    var safe = given.replace(Regex("[\\\\/:*?\"<>|\\p{Cntrl}]"), "_")
    if (safe.lowercase(Locale.ROOT).endsWith(".torrent")) safe = safe.dropLast(".torrent".length)
    // Short enough for a file name even in a script of three bytes a letter.
    return safe.take(60) + ".torrent"
}
