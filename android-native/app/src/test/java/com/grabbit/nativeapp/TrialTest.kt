package com.grabbit.nativeapp

import com.grabbit.nativeapp.ui.newerRelease
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class TrialTest {
    @Test fun offersOnlyANewerReleaseOfItsOwn() {
        val json = """[{"tag_name":"v1.5.99"},{"tag_name":"native-v0.1.9"},{"tag_name":"native-v0.1.42"},
            {"tag_name":"native-v0.1.50","draft":true}]"""
        assertEquals(42, newerRelease(json, 41)?.number)
        assertEquals("https://github.com/blossqt/grabbit/releases/tag/native-v0.1.42", newerRelease(json, 8)?.page)
        assertNull(newerRelease(json, 42))
        assertNull(newerRelease("[]", 1))
    }
}
