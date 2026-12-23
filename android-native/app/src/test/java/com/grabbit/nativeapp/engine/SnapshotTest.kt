package com.grabbit.nativeapp.engine

import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertSame
import org.junit.Assert.assertTrue
import org.junit.Test

class SnapshotTest {
    private val json = """
        {"boot":"b","running":true,"held":false,
         "stats":{"download_speed":10,"upload_speed":2},
         "messages":[[3,"error","No space"]],
         "tasks":[
          {"id":"old","name":"A","kind":"file","state":"completed","status":"Done","progress":1,
           "done":5,"total":5,"finished":true,"added_at":1.0},
          {"id":"new","name":"B","kind":"torrent","state":"downloading","status":"Downloading",
           "progress":0.5,"down_speed":10,"error":null,"added_at":2.0}]}
    """

    private fun snapshot() = parseSnapshot(JSONObject(json))

    @Test
    fun frameTimeAndFormatSurviveTheWire() {
        val link = parseReadLink(JSONObject().put("duration", 65.75))
        assertEquals(65.75, link.duration, 0.0)
        val value = encodeChoice(Choice(type = "image", frameAt = 12.125, frameFormat = "jpg"))
        assertEquals(12.125, value.getDouble("frame_at"), 0.0)
        assertEquals("jpg", value.getString("frame_format"))
    }

    @Test
    fun readsASnapshot() {
        val s = snapshot()
        assertTrue(s.running)
        assertEquals(10L, s.downSpeed)
        assertEquals(listOf(Note(3, "error", "No space")), s.notes)
        assertEquals(listOf("new", "old"), s.downloads.map { it.id })
        assertEquals(Kind.TORRENT, s.downloads[0].kind)
        assertEquals("", s.downloads[0].error)
    }

    @Test
    fun mergeKeepsWhatDidNotChange() {
        val first = snapshot().downloads
        assertSame(first, merge(first, snapshot().downloads))
        val moved = snapshot().downloads.map { if (it.id == "new") it.copy(progress = 0.6f) else it }
        val merged = merge(first, moved)
        assertSame(first[1], merged[1])
        assertEquals(0.6f, merged[0].progress)
    }

    @Test
    fun staleSnapshotLeavesTheListAlone() {
        val shown = Home(downloads = paused(snapshot().downloads, setOf("new")))
        val home = applySnapshot(shown, snapshot(), stale = true, message = null)
        assertSame(shown.downloads, home.downloads)
        assertEquals(Link.READY, home.link)
        val fresh = applySnapshot(shown, snapshot(), stale = false, message = null)
        assertEquals(State.DOWNLOADING, fresh.downloads[0].state)
    }

    @Test
    fun tapsShowAtOnce() {
        val list = snapshot().downloads
        val ids = setOf("new", "old")
        val after = paused(list, ids)
        assertEquals(State.PAUSED, after[0].state)
        assertEquals(0L, after[0].downSpeed)
        assertEquals(State.COMPLETED, after[1].state)
        assertEquals(State.QUEUED, resumed(after, ids)[0].state)
        assertEquals(listOf("old"), removed(list, setOf("new")).map { it.id })
    }

    @Test
    fun keptListComesBackStill() {
        val back = decodeDownloads(encodeDownloads(snapshot().downloads))
        assertEquals(snapshot().downloads.map { it.copy(downSpeed = 0) }, back)
    }

    @Test
    fun allPiecesIsSentAsNull() {
        assertTrue(encodeChoice(Choice()).isNull("pieces"))
        assertTrue(encodeChoice(Choice()).has("pieces"))
        assertEquals(2, encodeChoice(Choice(pieces = listOf(1, 3))).getJSONArray("pieces").length())
    }

    @Test
    fun readsALink() {
        val link = parseReadLink(
            JSONObject("""{"id":7,"url":"u","picture":null,"types":[["video","Video"]],"pieces":[]}"""),
        )
        assertEquals("7", link.id)
        assertNull(link.picture)
        assertEquals(listOf(Option("video", "Video")), link.types)
    }
}
