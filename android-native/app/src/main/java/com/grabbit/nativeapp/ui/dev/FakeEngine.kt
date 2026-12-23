package com.grabbit.nativeapp.ui.dev

import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.LinearGradient
import android.graphics.Paint
import android.graphics.Shader
import com.grabbit.nativeapp.engine.Choice
import com.grabbit.nativeapp.engine.Download
import com.grabbit.nativeapp.engine.Engine
import com.grabbit.nativeapp.engine.Home
import com.grabbit.nativeapp.engine.Kind
import com.grabbit.nativeapp.engine.Link
import com.grabbit.nativeapp.engine.Message
import com.grabbit.nativeapp.engine.Option
import com.grabbit.nativeapp.engine.Picture
import com.grabbit.nativeapp.engine.Piece
import com.grabbit.nativeapp.engine.ReadLink
import com.grabbit.nativeapp.engine.State
import java.io.File
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch

/**
 * Made-up downloads, for screenshots and frame timings: 60 of them, five moving four times a
 * second. Nothing is fetched. pictures are local files to use as thumbnails.
 */
class FakeEngine(private val pictures: List<String> = emptyList()) : Engine {
    private val state = MutableStateFlow(start())
    override val home: StateFlow<Home> = state.asStateFlow()

    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Default)
    private var ticking: Job? = null
    private var messages = 0L

    fun setVisible(visible: Boolean) {
        ticking?.cancel()
        ticking = if (!visible) null else scope.launch {
            while (isActive) {
                delay(250)
                state.update(::tick)
            }
        }
    }

    private fun tick(now: Home): Home {
        val moved = now.downloads.map {
            if (it.state != State.DOWNLOADING) return@map it
            val step = it.total / 400
            val done = if (it.done + step >= it.total) it.total / 20 else it.done + step
            val speed = step * 4 + (done % 97) * 1024
            it.copy(
                done = done,
                progress = done.toFloat() / it.total,
                downSpeed = speed,
                eta = (it.total - done) / maxOf(1, speed),
            )
        }
        return now.copy(downloads = moved, downSpeed = moved.sumOf { it.downSpeed })
    }

    private fun start(): Home {
        val names = listOf(
            "Northern lights timelapse.mp4" to Kind.VIDEO,
            "Mountain cabin.jpg" to Kind.PHOTO,
            "linux-distribution-live.iso" to Kind.TORRENT,
            "Field recording, rain.pdf" to Kind.FILE,
            "How paper is made.mp4" to Kind.VIDEO,
            "Harbour at dawn.jpg" to Kind.PHOTO,
            "Open film collection" to Kind.TORRENT,
            "Bread recipes.zip" to Kind.FILE,
        )
        val idle = listOf(State.COMPLETED, State.PAUSED, State.COMPLETED, State.ERROR, State.SEEDING, State.QUEUED)
        val downloads = List(60) { number ->
            val (name, kind) = names[number % names.size]
            val wanted = if (number < 5) State.DOWNLOADING else idle[number % idle.size]
            val now = if (wanted == State.SEEDING && kind != Kind.TORRENT) State.COMPLETED else wanted
            val total = (number % 9 + 1) * 48L * 1024 * 1024
            val whole = now == State.COMPLETED || now == State.SEEDING
            val done = if (whole) total else total * (number % 7 + 1) / 9
            Download(
                id = "demo$number",
                name = if (number < names.size) name else "${number / names.size + 1} - $name",
                kind = kind,
                state = now,
                status = now.wire.replaceFirstChar { it.uppercase() },
                progress = done.toFloat() / total,
                done = done,
                total = total,
                downSpeed = if (now == State.DOWNLOADING) (number + 1) * 700_000L else 0,
                upSpeed = if (now == State.SEEDING) 240_000 else 0,
                eta = if (now == State.DOWNLOADING) 90L + number * 40 else 0,
                seeds = 12,
                connections = if (kind == Kind.TORRENT && now != State.PAUSED) 19 else 0,
                finished = whole,
                error = if (now == State.ERROR) "403 Forbidden" else "",
                thumbnail = if (pictures.isNotEmpty() && (kind == Kind.VIDEO || kind == Kind.PHOTO)) {
                    pictures[number % pictures.size]
                } else "",
                addedAt = 1_000_000.0 - number,
            )
        }
        return Home(downloads = downloads, upSpeed = 366_000, link = Link.READY)
    }

    override suspend fun read(url: String): ReadLink {
        delay(600)
        return when {
            "error" in url -> read(url, "Nothing to show").copy(
                failed = true,
                canSaveAsFile = true,
                title = url,
                about = "This page has no video or picture that can be read",
            )
            "post" in url -> read(url, "Nine views of the coast").copy(
                about = "Example site · 8 photos · 1 video",
                pieces = List(9) {
                    Piece(
                        place = it,
                        kind = if (it == 4) Kind.VIDEO else Kind.PHOTO,
                        picture = picture(it),
                        seconds = if (it == 4) 42.0 else 0.0,
                    )
                },
            )
            else -> read(url, "Northern lights over a frozen lake").copy(
                about = "Example site · Sample channel · 3:25",
                picture = picture(0),
                types = listOf(Option("video", "Video"), Option("audio", "Audio"), Option("gif", "GIF")),
                type = "video",
                qualities = listOf(
                    Option("best", "Source (1080p)"), Option("720", "720p"),
                    Option("480", "480p"), Option("360", "360p"),
                ),
                quality = "best",
                containers = listOf(Option("mp4", "MP4"), Option("mkv", "MKV"), Option("any", "Original")),
                container = "mp4",
                audio = listOf(Option("audio_mp3", "MP3"), Option("audio_flac", "FLAC"), Option("audio_best", "Original")),
                audioChoice = "audio_mp3",
                audioNotes = mapOf("audio_mp3" to "Source: Opus, 160 kbps"),
                gifNote = "The first 30 seconds, 480 pixels wide, 15 frames a second.",
            )
        }
    }

    private fun picture(number: Int) =
        if (pictures.isEmpty()) null else Picture(pictures[number % pictures.size])

    private fun read(url: String, title: String) = ReadLink(
        id = "read", url = url, title = title, about = "", failed = false, canSaveAsFile = false,
        picture = null, types = emptyList(), type = "", qualities = emptyList(), quality = "",
        containers = emptyList(), container = "", audio = emptyList(), audioChoice = "",
        audioNotes = emptyMap(), gifNote = "", pieces = emptyList(),
    )

    override fun download(link: ReadLink, choice: Choice) = say("Added ${link.title}")
    override fun forget(link: ReadLink) = Unit

    override fun pause(ids: Collection<String>) = change(ids, State.PAUSED, "Paused")
    override fun resume(ids: Collection<String>) = change(ids, State.DOWNLOADING, "Downloading")

    private fun change(ids: Collection<String>, to: State, words: String) = state.update { now ->
        now.copy(downloads = now.downloads.map {
            if (it.id in ids) it.copy(state = to, status = words, downSpeed = 0, eta = 0, error = "") else it
        })
    }

    override fun remove(ids: Collection<String>, deleteFiles: Boolean) =
        state.update { now -> now.copy(downloads = now.downloads.filterNot { it.id in ids }) }

    override fun open(id: String) = say("Demo: there is no file to open")
    override fun share(ids: Collection<String>) = say("Demo: there is nothing to share")

    private fun say(text: String) {
        val number = ++messages
        state.update { it.copy(message = Message(number, text, isError = false)) }
    }

    override fun dismissMessage(number: Long) =
        state.update { if (it.message?.number == number) it.copy(message = null) else it }
}

/** A few plain gradients saved as files, so the demo has pictures to decode and scroll. */
fun demoPictures(folder: File): List<String> {
    val colours = listOf(
        0xFF1B3A5B to 0xFF6FD6B0, 0xFF5B2A4A to 0xFFFFB38A, 0xFF234D3B to 0xFFE8E29A,
        0xFF2B2A6B to 0xFFD59BFF, 0xFF6B3A2B to 0xFFFFD1DC, 0xFF1F5A6B to 0xFFA8E6FF,
    )
    return colours.mapIndexed { number, (from, to) ->
        val file = File(folder, "demo-picture-$number.png")
        if (!file.exists()) {
            val bitmap = Bitmap.createBitmap(640, 360, Bitmap.Config.ARGB_8888)
            val paint = Paint().apply {
                shader = LinearGradient(0f, 0f, 640f, 360f, from.toInt(), to.toInt(), Shader.TileMode.CLAMP)
            }
            Canvas(bitmap).drawPaint(paint)
            file.outputStream().use { bitmap.compress(Bitmap.CompressFormat.PNG, 100, it) }
            bitmap.recycle()
        }
        file.absolutePath
    }
}
