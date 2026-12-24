package com.grabbit.nativeapp.engine

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class StableReleaseTest {
    private val host = "https://github.com/blossqt/grabbit/releases/download"

    private fun release(
        tag: String,
        apk: String,
        draft: Boolean = false,
        prerelease: Boolean = false,
        dm: Boolean = false,
    ): String {
        val name = "Grabbit-$apk-arm64"
        fun asset(file: String, digest: String = "null") =
            """{"name":"$file","size":100,"digest":$digest,"browser_download_url":"$host/$tag/$file"}"""
        val assets = listOfNotNull(
            asset("Grabbit-windows.zip"),
            asset("$name.apk", "\"sha256:${"a".repeat(64)}\""),
            asset("$name.apk.sha256"),
            if (dm) asset("$name.dm") else null,
        )
        return """{"tag_name":"$tag","draft":$draft,"prerelease":$prerelease,""" +
            """"assets":[${assets.joinToString(",")}]}"""
    }

    // 1.6.0's code.
    private val installed = 200_010_600

    @Test fun takesTheVersionFromTheApkNotTheTag() {
        val json = "[" + listOf(
            release("v1.6.5", "1.6.2"), // carried over
            release("v1.6.2", "1.6.2", dm = true),
            release("v1.6.1", "1.6.1"),
        ).joinToString(",") + "]"
        val found = newerRelease(json, installed, stable = true)!!
        assertEquals(200_010_602, found.number)
        assertEquals("1.6.2", found.version)
        assertEquals("https://github.com/blossqt/grabbit/releases/tag/v1.6.5", found.page)
        assertEquals("$host/v1.6.5/Grabbit-1.6.2-arm64.apk", found.apk)
        assertEquals("$host/v1.6.5/Grabbit-1.6.2-arm64.apk.sha256", found.sumUrl)
        assertNull(found.dm)
        assertNull(newerRelease(json, found.number, stable = true))
        // A later release with an older APK is nothing new.
        assertNull(newerRelease("[${release("v1.7.0", "1.6.0")}]", installed, stable = true))
    }

    @Test fun passesOverWhatIsNotAnOrdinaryRelease() {
        val json = "[" + listOf(
            release("v1.9.0", "1.9.0", draft = true),
            release("v1.8.0", "1.8.0", prerelease = true),
            release("native-v0.1.900", "0.1.900", prerelease = true),
            release("other-1.7.0", "1.7.0"),
        ).joinToString(",") + "]"
        assertNull(newerRelease(json, installed, stable = true))
    }

    @Test fun theEarlyVersionPassesOverStableOnes() {
        val json = "[${release("v1.9.0", "1.9.0")}]"
        assertNull(newerRelease(json, 1))
        val early = "[${release("native-v0.1.7", "0.1.7", prerelease = true)}]"
        assertEquals("0.1.7", newerRelease(early, 1)!!.version)
    }
}
