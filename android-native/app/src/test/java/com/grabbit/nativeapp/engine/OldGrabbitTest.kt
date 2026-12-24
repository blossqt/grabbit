package com.grabbit.nativeapp.engine

import java.io.File
import java.nio.file.Files
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder

class OldGrabbitTest {
    @get:Rule val temporary = TemporaryFolder()

    private fun File.make(path: String): File = File(this, path).also {
        it.parentFile?.mkdirs()
        it.writeText("x")
    }

    @Test fun clearsOnlyWhatTheOldAppUnpacked() {
        val files = temporary.newFolder("files")
        val gone = listOf(
            "app/main.pyc", "app/private.version", "app/_python_bundle/modules/a.so",
            "app/.kivy/config.ini", ".kivy/config.ini", "tools/cacert.pem", "grabbit/tools/aria2c",
            "grabbit/updates/Grabbit-1.5.87-arm64.apk",
        ).map { files.make(it) }
        val kept = listOf(
            "app/Download/film.mp4", "app/Download/album/song.mp3", "grabbit/tasks.json",
            "grabbit/settings.json", "grabbit/torrents/a.torrent", "python/app/native_main.pyc",
            "python.new/half",
        ).map { files.make(it) }

        clearOldGrabbit(files)
        clearOldGrabbit(files) // again, as after being cut short

        gone.forEach { assertFalse(it.path, it.exists()) }
        kept.forEach { assertTrue(it.path, it.isFile) }
        assertEquals(listOf("Download"), File(files, "app").list()!!.toList())
        assertFalse(File(files, "tools").exists())
    }

    @Test fun neverFollowsALink() {
        val files = temporary.newFolder("files")
        val outside = temporary.newFolder("outside")
        val precious = outside.make("precious")
        File(files, "app").mkdirs()
        File(files, "tools").mkdirs()
        val links = listOf("app/folder", "tools/ffmpeg", ".kivy").map { File(files, it) }
        links.forEach { Files.createSymbolicLink(it.toPath(), outside.toPath()) }

        clearOldGrabbit(files)

        assertTrue(precious.isFile)
        links.forEach { assertFalse(it.path, Files.isSymbolicLink(it.toPath())) }
    }

    @Test fun doesNothingWhereThereWasNoOldApp() {
        val files = temporary.newFolder("files")
        clearOldGrabbit(files)
        assertEquals(0, files.list()!!.size)
    }
}
