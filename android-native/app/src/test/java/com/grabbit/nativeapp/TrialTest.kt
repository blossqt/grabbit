package com.grabbit.nativeapp

import com.grabbit.nativeapp.engine.newerRelease
import com.grabbit.nativeapp.engine.rangeEnd
import com.grabbit.nativeapp.engine.rangeMatches
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class TrialTest {
    private val host = "https://github.com/blossqt/grabbit/releases/download"

    private fun release(number: Int, from: String = host, apk: Boolean = true, draft: Boolean = false): String {
        val tag = "native-v0.1.$number"
        val name = "Grabbit-0.1.$number-arm64"
        fun asset(file: String, digest: String = "null") =
            """{"name":"$file","size":100,"digest":$digest,"browser_download_url":"$from/$tag/$file"}"""
        val assets = listOfNotNull(
            if (apk) asset("$name.apk", "\"sha256:${"a".repeat(64)}\"") else null,
            asset("$name.apk.sha256"),
            asset("$name.dm"),
        )
        return """{"tag_name":"$tag","draft":$draft,"assets":[${assets.joinToString(",")}]}"""
    }

    @Test fun offersOnlyANewerReleaseOfItsOwn() {
        val json = "[" + listOf(
            """{"tag_name":"v1.5.99","assets":[]}""", release(9), release(42),
            release(45, apk = false), release(46, from = "https://example.com"), release(50, draft = true),
        ).joinToString(",") + "]"
        val found = newerRelease(json, 41)!!
        assertEquals(42, found.number)
        assertEquals("https://github.com/blossqt/grabbit/releases/tag/native-v0.1.42", found.page)
        assertEquals("$host/native-v0.1.42/Grabbit-0.1.42-arm64.apk", found.apk)
        assertEquals("$host/native-v0.1.42/Grabbit-0.1.42-arm64.dm", found.dm)
        assertEquals("a".repeat(64), found.sha256)
        assertEquals(100L, found.size)
        assertNull(newerRelease(json, 42))
        assertNull(newerRelease("[]", 1))
    }

    @Test fun asksForAPieceAtATime() {
        val piece = 8L * 1024 * 1024
        assertEquals(piece - 1, rangeEnd(0, 3 * piece))
        assertEquals(2 * piece + 4, rangeEnd(2 * piece, 2 * piece + 5))
        assertTrue(rangeMatches("bytes 10-19/100", 10, 19, 100))
        assertFalse(rangeMatches("bytes 0-19/100", 10, 19, 100))
        assertFalse(rangeMatches("bytes 10-19/101", 10, 19, 100))
        assertFalse(rangeMatches(null, 10, 19, 100))
    }
}
