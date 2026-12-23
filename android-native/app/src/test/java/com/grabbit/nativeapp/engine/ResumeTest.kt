package com.grabbit.nativeapp.engine

import org.junit.Assert.assertEquals
import org.junit.Test

class ResumeTest {
    @Test fun onlyActiveDownloadsRestart() {
        val queue = """{"tasks":[{"state":"paused"},{"state":"error"},{"state":"completed"},
            {"state":"unknown"},null,{"state":"downloading"},{"state":"seeding"},{"state":"queued"}]}"""
        assertEquals(3, interruptedDownloads(queue))
        assertEquals(0, interruptedDownloads("""{"tasks":[{"state":"paused"}]}"""))
        assertEquals(0, interruptedDownloads("{}"))
    }
}
