package com.grabbit.nativeapp.engine

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class LinksTest {
    @Test
    fun findsTheLinkInSharedText() {
        assertEquals("https://example.com/v?a=1", linkIn("Look at this https://example.com/v?a=1 now"))
        assertEquals("magnet:?xt=urn:btih:abc", linkIn("magnet:?xt=urn:btih:abc"))
        assertEquals("http://example.com/a", linkIn("first:\nhttp://example.com/a\nhttps://example.com/b"))
    }

    @Test
    fun stopsAtWideSpaces() {
        assertEquals("https://example.com/a", linkIn("https://example.com/a\u00a0more"))
    }

    @Test
    fun noLink() {
        assertNull(linkIn("nothing here"))
        assertNull(linkIn(""))
        assertNull(linkIn("https://"))
    }
}
