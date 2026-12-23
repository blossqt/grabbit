package com.grabbit.nativeapp.engine

import android.content.Context
import android.content.Intent
import android.net.Uri
import android.provider.OpenableColumns
import android.util.Log
import androidx.core.content.IntentCompat
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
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
 * go to Engine.read. Null when the intent has nothing. The intent is emptied at
 * once, so coming back to the app does not bring the same link again; what is
 * returned gets the link, copying a file off the main thread if there is one.
 * Call from onCreate and onNewIntent.
 */
fun takeLink(context: Context, intent: Intent?): (suspend () -> String?)? {
    if (intent == null) return null
    // Reopened from the recent apps, Android hands the old intent over again.
    if (intent.flags and Intent.FLAG_ACTIVITY_LAUNCHED_FROM_HISTORY != 0) return null
    return try {
        val action = intent.action
        if (action != Intent.ACTION_SEND && action != Intent.ACTION_VIEW) return null
        var text = ""
        var file: Uri? = null
        if (action == Intent.ACTION_VIEW) {
            val data = intent.data
            when (data?.scheme?.lowercase(Locale.ROOT)) {
                null -> Unit
                "content", "file" -> file = data
                else -> text = data.toString()
            }
        } else {
            val sent = intent.getCharSequenceExtra(Intent.EXTRA_TEXT)?.toString().orEmpty()
            // Some apps attach a preview picture beside the link: the link wins.
            val link = if (intent.type == TORRENT) null else linkIn(sent)
            if (link == null) file = IntentCompat.getParcelableExtra(intent, Intent.EXTRA_STREAM, Uri::class.java)
            text = link ?: sent.trim()
        }
        intent.action = Intent.ACTION_MAIN
        intent.removeExtra(Intent.EXTRA_TEXT)
        intent.removeExtra(Intent.EXTRA_STREAM)
        intent.data = null

        val handed = file
        if (handed == null && text.isEmpty()) return null
        val app = context.applicationContext
        suspend {
            val copy = handed?.let { withContext(Dispatchers.IO) { copyTorrent(app, it) } }
            copy ?: text.ifEmpty { null }
        }
    } catch (e: RuntimeException) {
        Log.w(TAG, "could not take what was sent", e)
        null
    }
}

/** A readable address is not a path: copy it where the link reader can open it. */
private fun copyTorrent(context: Context, uri: Uri): String? {
    var copy: File? = null
    return try {
        when (uri.scheme) {
            // "a user part before the authority" reaches our own provider just the same.
            "content" -> if (uri.authority?.substringAfterLast('@') == context.packageName + ".files") return null
            // Another app must not have us read our own private files.
            "file" -> {
                val path = File(uri.path ?: return null).canonicalPath
                if (path.startsWith(context.filesDir.canonicalFile.parentFile?.path + "/")) return null
            }
            else -> return null
        }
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
