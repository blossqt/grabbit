package com.grabbit.nativeapp.engine

import android.content.ActivityNotFoundException
import android.content.ClipData
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.util.Log
import android.webkit.MimeTypeMap
import androidx.core.content.FileProvider
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import java.io.File
import java.util.Locale

/**
 * Gives finished downloads to other apps: a player to open one, the share
 * sheet to send them on. Each answers "" for done, or why not.
 */
internal object Handover {
    const val GONE = "gone"
    const val NO_APP = "no-app"
    const val FAILED = "failed"
    private const val TAG = "GrabbitFiles"

    /** The first file of several: Android has no way to open a torrent's folder. */
    suspend fun open(context: Context, paths: List<String>): String {
        val file = withContext(Dispatchers.IO) { shared(context, paths).firstOrNull() } ?: return GONE
        return give(context) {
            Intent(Intent.ACTION_VIEW)
                .setDataAndType(address(context, file), typeOf(file.name, "*/*"))
                .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
        }
    }

    suspend fun share(context: Context, paths: List<String>): String {
        val files = withContext(Dispatchers.IO) { shared(context, paths).toList() }
        if (files.isEmpty()) return GONE
        return give(context) {
            val addresses = ArrayList<Uri>(files.map { address(context, it) })
            var type: String? = null
            for (file in files) type = commonType(type, typeOf(file.name, "application/octet-stream"))
            val intent = if (addresses.size == 1) {
                Intent(Intent.ACTION_SEND).putExtra(Intent.EXTRA_STREAM, addresses[0])
            } else {
                Intent(Intent.ACTION_SEND_MULTIPLE).putParcelableArrayListExtra(Intent.EXTRA_STREAM, addresses)
            }
            intent.type = type
            // The leave to read travels with the clip, and the share sheet passes it on.
            val clip = ClipData.newRawUri("", addresses[0])
            for (i in 1 until addresses.size) clip.addItem(ClipData.Item(addresses[i]))
            intent.clipData = clip
            intent.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
            Intent.createChooser(intent, null)
        }
    }

    // Only where downloads are: shared storage, and the folder the older Grabbit used without the
    // storage permission - never the app's other private files.
    private fun shared(context: Context, paths: List<String>): Sequence<File> {
        val old = File(context.filesDir, "app/Download").canonicalPath + "/"
        return paths.asSequence().map { File(it) }.filter {
            it.isFile && it.canonicalPath.let { path -> path.startsWith("/storage/") || path.startsWith(old) }
        }
    }

    private fun address(context: Context, file: File): Uri =
        FileProvider.getUriForFile(context, context.packageName + ".files", file)

    /** make looks at the files, so it runs off the main thread; only the start is on it. */
    private suspend fun give(context: Context, make: () -> Intent): String = try {
        val intent = withContext(Dispatchers.IO) { make().addFlags(Intent.FLAG_ACTIVITY_NEW_TASK) }
        withContext(Dispatchers.Main) { context.startActivity(intent) }
        ""
    } catch (e: CancellationException) {
        // A RuntimeException too, but not a failure.
        throw e
    } catch (e: ActivityNotFoundException) {
        NO_APP
    } catch (e: RuntimeException) {
        Log.w(TAG, "could not hand a file over", e)
        FAILED
    }

    private fun typeOf(name: String, otherwise: String): String {
        val extension = name.substringAfterLast('.', "").lowercase(Locale.ROOT)
        return MimeTypeMap.getSingleton().getMimeTypeFromExtension(extension) ?: otherwise
    }
}

/** One type for several files: theirs if shared, video/ and the like for one family. */
internal fun commonType(kind: String?, other: String): String {
    if (kind == null || kind == other) return other
    val slash = kind.indexOf('/')
    if (slash > 0 && other.startsWith(kind.substring(0, slash + 1))) return kind.substring(0, slash) + "/*"
    return "*/*"
}

/** Why Android could not take a file, in the words the old app used; null if it did. */
internal fun handedMessage(answer: String, name: String): String? {
    if (answer.isEmpty()) return null
    val dot = name.lastIndexOf('.')
    val kind = if (dot > 0) name.substring(dot + 1).uppercase(Locale.ROOT) else ""
    return when (answer) {
        Handover.GONE -> if (name == "They") "They have been moved or deleted" else "$name has been moved or deleted"
        Handover.NO_APP ->
            if (kind.isNotEmpty()) "Nothing on this phone opens $kind files"
            else "Nothing on this phone opens this kind of file"
        else -> "Android did not accept it"
    }
}
