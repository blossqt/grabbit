package com.grabbit.nativeapp.engine

import android.content.Context
import java.io.File
import java.io.IOException
import java.io.InputStream
import java.util.zip.ZipInputStream

/** Puts the Python that ships inside the APK onto the disk, where it can be run from. */
internal object PythonHome {
    private const val MARKER = ".version"

    /**
     * The folder, unpacked and current. Takes seconds the first time: never on
     * the main thread. Everything goes into a side folder that is renamed once
     * whole, so a run cut short is simply done again.
     */
    @Synchronized
    fun ensure(context: Context): File {
        val home = File(context.filesDir, "python")
        val wanted = context.assets.open("python.version").use { it.readBytes().decodeToString().trim() }
        val marker = File(home, MARKER)
        if (marker.isFile && marker.readText() == wanted) return home

        val fresh = File(context.filesDir, "python.new")
        val old = File(context.filesDir, "python.old")
        fresh.deleteRecursively()
        old.deleteRecursively()
        if (!fresh.mkdirs()) throw IOException("could not make ${fresh.name}")
        context.assets.open("python.zip").use { unzip(it, fresh) }
        // Written inside the folder, so the rename carries it: never a marker without its files.
        File(fresh, MARKER).writeText(wanted)
        if (home.exists() && !home.renameTo(old)) home.deleteRecursively()
        if (!fresh.renameTo(home)) throw IOException("could not put Python in place")
        old.deleteRecursively()
        return home
    }

    fun unzip(input: InputStream, into: File) {
        val root = into.canonicalPath + File.separator
        ZipInputStream(input.buffered()).use { zip ->
            while (true) {
                val entry = zip.nextEntry ?: break
                val target = File(into, entry.name)
                // A name with ".." in it must not write outside the folder.
                if (!target.canonicalPath.startsWith(root)) {
                    throw IOException("bad name in the archive: ${entry.name}")
                }
                if (entry.isDirectory) {
                    target.mkdirs()
                } else {
                    target.parentFile?.mkdirs()
                    target.outputStream().use { zip.copyTo(it) }
                }
            }
        }
    }
}
