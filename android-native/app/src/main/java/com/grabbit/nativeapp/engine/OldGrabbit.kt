package com.grabbit.nativeapp.engine

import android.content.Context
import android.util.Log
import java.io.File
import java.nio.file.Files

/** Clears away what the older, Kivy Grabbit unpacked, once the stable build has replaced it. */
internal object OldGrabbit {
    private var done = false

    /** Once while the app lives: never on the main thread. */
    @Synchronized
    fun clear(context: Context) {
        if (done) return
        done = true
        try {
            clearOldGrabbit(context.filesDir)
        } catch (e: RuntimeException) {
            Log.w("GrabbitOld", "could not clear the old app's files", e)
        }
    }
}

/**
 * [files] is the app's private folder. A run cut short is finished by the next, so nothing marks
 * it as done. The rest of files/grabbit is the download list and settings, which both apps use.
 */
internal fun clearOldGrabbit(files: File) {
    val app = File(files, "app")
    if (!isLink(app)) {
        // Without the storage permission, finished downloads went to app/Download, and the list
        // still points at them there.
        app.listFiles()?.filterNot { it.name == "Download" }?.forEach(::remove)
    }
    remove(File(files, ".kivy"))
    remove(File(files, "tools"))
    val data = File(files, "grabbit")
    if (!isLink(data)) remove(File(data, "tools"))
}

private fun isLink(file: File) = Files.isSymbolicLink(file.toPath())

/** A link goes; what it points at stays. What will not go is left for another time. */
private fun remove(file: File) {
    if (!isLink(file)) file.listFiles()?.forEach(::remove)
    file.delete()
}
