package com.grabbit.nativeapp.engine

import org.json.JSONArray
import org.json.JSONObject

/*
 * Reading what Python sends, and fitting it over what is on screen. No Android
 * in here, so all of it can be tested on a desktop.
 */

internal data class Note(val number: Long, val level: String, val text: String)

internal data class Snapshot(
    val running: Boolean,
    val held: Boolean,
    val downSpeed: Long,
    val upSpeed: Long,
    val notes: List<Note>,
    /** Newest first. */
    val downloads: List<Download>,
)

/** A string, or "" - org.json turns a JSON null into the word "null". */
internal fun JSONObject.text(key: String): String = if (isNull(key)) "" else optString(key)

private fun <T> JSONArray?.objects(make: (JSONObject) -> T): List<T> {
    if (this == null) return emptyList()
    return (0 until length()).mapNotNull { i -> optJSONObject(i)?.let(make) }
}

internal fun parseSnapshot(json: JSONObject): Snapshot {
    val stats = json.optJSONObject("stats")
    val messages = json.optJSONArray("messages")
    val notes = if (messages == null) emptyList() else (0 until messages.length()).mapNotNull { i ->
        messages.optJSONArray(i)?.let { Note(it.optLong(0), it.optString(1), it.optString(2)) }
    }
    return Snapshot(
        running = json.optBoolean("running", false),
        held = json.optBoolean("held", false),
        downSpeed = stats?.optLong("download_speed") ?: 0L,
        upSpeed = stats?.optLong("upload_speed") ?: 0L,
        notes = notes,
        downloads = parseDownloads(json.optJSONArray("tasks")),
    )
}

internal fun parseDownloads(tasks: JSONArray?): List<Download> =
    tasks.objects(::parseDownload).filter { it.id.isNotEmpty() }.sortedByDescending { it.addedAt }

private fun kindOf(wire: String) = when (wire) {
    "video" -> Kind.VIDEO
    "photo" -> Kind.PHOTO
    "torrent" -> Kind.TORRENT
    else -> Kind.FILE
}

private fun Kind.wire() = when (this) {
    Kind.VIDEO -> "video"
    Kind.PHOTO -> "photo"
    Kind.TORRENT -> "torrent"
    Kind.FILE -> "file"
}

private fun parseDownload(json: JSONObject): Download {
    val progress = json.optDouble("progress", 0.0)
    return Download(
        id = json.text("id"),
        name = json.text("name"),
        kind = kindOf(json.text("kind")),
        state = State.of(json.text("state")),
        status = json.text("status"),
        progress = if (progress.isNaN()) 0f else progress.toFloat().coerceIn(0f, 1f),
        done = json.optLong("done"),
        total = json.optLong("total"),
        downSpeed = json.optLong("down_speed"),
        upSpeed = json.optLong("up_speed"),
        eta = json.optLong("eta"),
        seeds = json.optInt("seeds"),
        connections = json.optInt("connections"),
        finished = json.optBoolean("finished", false),
        error = json.text("error"),
        thumbnail = json.text("thumbnail"),
        addedAt = json.optDouble("added_at", 0.0).let { if (it.isNaN()) 0.0 else it },
    )
}

/** The list as it is kept between runs, in the same shape as a snapshot's. */
internal fun encodeDownloads(downloads: List<Download>): String {
    val array = JSONArray()
    for (d in downloads) {
        array.put(
            JSONObject()
                .put("id", d.id).put("name", d.name).put("kind", d.kind.wire())
                .put("state", d.state.wire).put("status", d.status)
                .put("progress", d.progress.toDouble())
                .put("done", d.done).put("total", d.total)
                .put("down_speed", d.downSpeed).put("up_speed", d.upSpeed)
                .put("eta", d.eta).put("seeds", d.seeds).put("connections", d.connections)
                .put("finished", d.finished).put("error", d.error)
                .put("thumbnail", d.thumbnail).put("added_at", d.addedAt),
        )
    }
    return array.toString()
}

/** A kept list: nothing in it is moving, as far as anyone knows yet. */
internal fun decodeDownloads(text: String): List<Download> = parseDownloads(JSONArray(text)).map {
    it.copy(downSpeed = 0, upSpeed = 0, eta = 0, seeds = 0, connections = 0)
}

/**
 * The new list, keeping the old object wherever nothing changed (and the old
 * list if nothing did at all), so the screen redraws only what moved.
 */
internal fun merge(old: List<Download>, new: List<Download>): List<Download> {
    val known = old.associateBy { it.id }
    val merged = new.map { fresh -> known[fresh.id]?.takeIf { it == fresh } ?: fresh }
    val same = merged.size == old.size && merged.indices.all { merged[it] === old[it] }
    return if (same) old else merged
}

/** A snapshot over what is on screen. A stale one was asked for before the last
 * tap, so its list would undo, for a second, what the tap did. */
internal fun applySnapshot(home: Home, snapshot: Snapshot, stale: Boolean, message: Message?): Home =
    home.copy(
        downloads = if (stale) home.downloads else merge(home.downloads, snapshot.downloads),
        downSpeed = snapshot.downSpeed,
        upSpeed = snapshot.upSpeed,
        link = if (snapshot.running) Link.READY else Link.STOPPED,
        held = snapshot.held,
        message = message ?: home.message,
    )

/* What a tap does, shown at once; the next snapshot has the last word. */

internal fun paused(list: List<Download>, ids: Set<String>): List<Download> = list.map {
    if (it.id !in ids || it.state == State.PAUSED || it.state == State.COMPLETED || it.state == State.ERROR) it
    else it.copy(state = State.PAUSED, status = "Paused", downSpeed = 0, upSpeed = 0, eta = 0)
}

internal fun resumed(list: List<Download>, ids: Set<String>): List<Download> = list.map {
    if (it.id !in ids || (it.state != State.PAUSED && it.state != State.ERROR)) it
    else it.copy(state = State.QUEUED, status = "Queued", error = "")
}

internal fun removed(list: List<Download>, ids: Set<String>): List<Download> = list.filter { it.id !in ids }

/* A link that has been read, and the choice made about it. */

private fun options(array: JSONArray?): List<Option> {
    if (array == null) return emptyList()
    return (0 until array.length()).mapNotNull { i ->
        array.optJSONArray(i)?.let { Option(it.optString(0), it.optString(1)) }
    }
}

private fun strings(json: JSONObject?): Map<String, String> {
    if (json == null) return emptyMap()
    val map = LinkedHashMap<String, String>()
    for (key in json.keys()) map[key] = json.text(key)
    return map
}

private fun picture(json: JSONObject?): Picture? {
    if (json == null || json.text("url").isEmpty()) return null
    return Picture(json.text("url"), strings(json.optJSONObject("headers")))
}

internal fun parseReadLink(json: JSONObject): ReadLink = ReadLink(
    id = json.text("id"),
    url = json.text("url"),
    title = json.text("title"),
    about = json.text("about"),
    failed = json.optBoolean("failed", false),
    canSaveAsFile = json.optBoolean("can_save_as_file", false),
    picture = picture(json.optJSONObject("picture")),
    types = options(json.optJSONArray("types")),
    type = json.text("type"),
    qualities = options(json.optJSONArray("qualities")),
    quality = json.text("quality"),
    containers = options(json.optJSONArray("containers")),
    container = json.text("container"),
    audio = options(json.optJSONArray("audio")),
    audioChoice = json.text("audio_choice"),
    audioNotes = strings(json.optJSONObject("audio_notes")),
    gifNote = json.text("gif_note"),
    duration = json.optDouble("duration", 0.0).takeIf { it.isFinite() && it > 0 } ?: 0.0,
    pieces = json.optJSONArray("pieces").objects {
        Piece(
            place = it.optInt("place"),
            kind = kindOf(it.text("kind")),
            picture = picture(it.optJSONObject("picture")),
            seconds = it.optDouble("seconds", 0.0).let { s -> if (s.isNaN()) 0.0 else s },
        )
    },
)

/** The answer to "preferences" and "set_preference". */
internal fun parsePreferences(array: JSONArray): List<Preference> = array.objects {
    Preference(
        key = it.text("key"),
        group = it.text("group"),
        title = it.text("title"),
        note = it.text("note"),
        options = options(it.optJSONArray("options")),
        value = it.text("value"),
    )
}.filter { it.key.isNotEmpty() }

internal fun encodeChoice(choice: Choice): JSONObject = JSONObject()
    .put("type", choice.type)
    .put("quality", choice.quality)
    .put("container", choice.container)
    .put("audio", choice.audio)
    // put(key, null) would drop the key; Python expects a null.
    .put("pieces", choice.pieces?.let { JSONArray(it) } ?: JSONObject.NULL)
    .put("as_file", choice.asFile)
    .put("frame_at", choice.frameAt)
    .put("frame_format", choice.frameFormat)
