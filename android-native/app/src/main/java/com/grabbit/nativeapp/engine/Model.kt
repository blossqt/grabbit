package com.grabbit.nativeapp.engine

import androidx.compose.runtime.Immutable
import kotlinx.coroutines.flow.StateFlow
import org.json.JSONObject

/**
 * What the screens know about the downloader, and what they can ask of it.
 *
 * The screens (ui/) are written against this file alone. EngineRepository
 * fills it in by talking to the Python downloader (python/native_host.py),
 * and a preview or a test can stand in for it with a fake.
 */
@Immutable
data class Download(
    val id: String,
    val name: String,
    val kind: Kind,
    val state: State,
    /** The state in words, or what it is busy with: "Waiting for Wi-Fi". */
    val status: String,
    /** 0..1. */
    val progress: Float,
    val done: Long,
    val total: Long,
    val downSpeed: Long,
    val upSpeed: Long,
    /** Seconds left; 0 when unknown. */
    val eta: Long,
    val seeds: Int,
    val connections: Int,
    /** Whole on the phone: completed, seeding, or paused after it was done. */
    val finished: Boolean,
    val error: String,
    val thumbnail: String,
    /** Seconds since 1970; the list is newest first. */
    val addedAt: Double,
) {
    val isTorrent get() = kind == Kind.TORRENT
}

enum class Kind { VIDEO, PHOTO, TORRENT, FILE }

enum class State(val wire: String) {
    QUEUED("queued"), METADATA("metadata"), EXTRACTING("extracting"), DOWNLOADING("downloading"),
    PROCESSING("processing"), CHECKING("checking"), SEEDING("seeding"), PAUSED("paused"),
    COMPLETED("completed"), ERROR("error");

    companion object {
        fun of(wire: String) = entries.firstOrNull { it.wire == wire } ?: QUEUED
    }
}

/** Everything the home screen draws. */
@Immutable
data class Home(
    val downloads: List<Download> = emptyList(),
    val downSpeed: Long = 0,
    val upSpeed: Long = 0,
    val link: Link = Link.STARTING,
    /** Wi-Fi only is on and there is no Wi-Fi. */
    val held: Boolean = false,
    val message: Message? = null,
)

enum class Link { STARTING, READY, STOPPED }

@Immutable
data class Message(val number: Long, val text: String, val isError: Boolean)

/** A key the downloader understands and the words shown for it. */
@Immutable
data class Option(val key: String, val label: String)

@Immutable
data class Picture(val url: String, val headers: Map<String, String> = emptyMap())

/** One photo or video of a post, ticked or not. */
@Immutable
data class Piece(val place: Int, val kind: Kind, val picture: Picture?, val seconds: Double)

/** A link that has been read. */
@Immutable
data class ReadLink(
    val id: String,
    val url: String,
    val title: String,
    val about: String,
    val failed: Boolean,
    /** A failed web link can still be saved as whatever the address answers. */
    val canSaveAsFile: Boolean,
    val picture: Picture?,
    /** Empty for links that offer no choice: files, torrents, photos alone. */
    val types: List<Option>,
    val type: String,
    val qualities: List<Option>,
    val quality: String,
    val containers: List<Option>,
    val container: String,
    val audio: List<Option>,
    val audioChoice: String,
    /** What the source's sound is, by audio key; may lack a key. */
    val audioNotes: Map<String, String>,
    val gifNote: String,
    /** More than one only for a post or a playlist. */
    val pieces: List<Piece>,
    val duration: Double = 0.0,
)

/** type is one of ReadLink.types' keys ('' when it offered none). */
@Immutable
data class Choice(
    val type: String = "",
    val quality: String = "",
    val container: String = "",
    val audio: String = "",
    /** The places ticked, or null for everything. */
    val pieces: List<Int>? = null,
    val asFile: Boolean = false,
    val frameAt: Double = 0.0,
    val frameFormat: String = "png",
)

/**
 * One setting of the downloader's. A switch when options is empty (value "true" or "false"),
 * otherwise one of the options' keys. The words come from Python (native_host.py).
 */
@Immutable
data class Preference(
    val key: String,
    /** The heading it goes under; settings of one group follow each other. */
    val group: String,
    val title: String,
    /** A line under the title, or "". */
    val note: String,
    val options: List<Option>,
    val value: String,
)

interface Engine {
    val home: StateFlow<Home>

    /** Reads a link; throws EngineException, and stops waiting when cancelled. */
    suspend fun read(url: String): ReadLink
    suspend fun preview(link: ReadLink, at: Double): ByteArray? = null
    /** Queues what was read. Returns at once; the list shows it a moment later. */
    fun download(link: ReadLink, choice: Choice)
    /** A read link that will not be downloaded. */
    fun forget(link: ReadLink)

    fun pause(ids: Collection<String>)
    fun resume(ids: Collection<String>)
    fun remove(ids: Collection<String>, deleteFiles: Boolean)

    /** Opens what a finished download made in another app. Says so in home.message if it cannot. */
    fun open(id: String)
    /** Android's share sheet with the files of these finished downloads. */
    fun share(ids: Collection<String>)
    fun dismissMessage(number: Long)

    /** The downloader's settings as they are now; throws EngineException. */
    suspend fun settings(): List<Preference>
    /** Changes one and answers with all of them as they then are; throws EngineException. */
    suspend fun set(key: String, value: String): List<Preference>

    /** Any other question of PROTOCOL.md that does no harm asked twice; throws EngineException. */
    suspend fun ask(op: String, params: JSONObject = JSONObject()): Any? =
        throw EngineException("The downloader is not running")
}

class EngineException(message: String) : Exception(message)
