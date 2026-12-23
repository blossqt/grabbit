package com.grabbit.nativeapp.engine

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertThrows
import org.junit.Test
import java.io.ByteArrayOutputStream
import java.io.File
import java.io.IOException
import java.nio.file.Files
import java.util.zip.ZipEntry
import java.util.zip.ZipOutputStream

class PlumbingTest {
    private fun zip(name: String): ByteArray {
        val bytes = ByteArrayOutputStream()
        ZipOutputStream(bytes).use {
            it.putNextEntry(ZipEntry(name))
            it.write(1)
            it.closeEntry()
        }
        return bytes.toByteArray()
    }

    @Test
    fun unzipStaysInItsFolder() {
        val root = Files.createTempDirectory("unzip").toFile()
        val into = File(root, "into").apply { mkdirs() }
        PythonHome.unzip(zip("app/x.py").inputStream(), into)
        assertEquals(1L, File(into, "app/x.py").length())
        assertThrows(IOException::class.java) { PythonHome.unzip(zip("../out").inputStream(), into) }
        assertFalse(File(root, "out").exists())
        root.deleteRecursively()
    }

    @Test
    fun readsEvents() {
        assertEquals(PyEvent.Ready(5, "s"), parseEvent("""{"event":"ready","port":5,"secret":"s"}"""))
        assertEquals(PyEvent.Hide, parseEvent("""{"event":"hide"}"""))
        assertNull(parseEvent("warming up"))
    }

    @Test
    fun saysWhyAFileWasNotTaken() {
        assertNull(handedMessage("", "a.mp4"))
        assertEquals("Nothing on this phone opens MP4 files", handedMessage(Handover.NO_APP, "a.mp4"))
        assertEquals("video/*", commonType("video/mp4", "video/webm"))
        assertEquals("*/*", commonType("video/mp4", "audio/mpeg"))
    }
}
