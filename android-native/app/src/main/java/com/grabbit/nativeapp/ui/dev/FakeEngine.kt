package com.grabbit.nativeapp.ui.dev

import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.LinearGradient
import android.graphics.Matrix
import android.graphics.Paint
import android.graphics.Path
import android.graphics.Shader
import android.graphics.SweepGradient
import com.grabbit.nativeapp.engine.Choice
import com.grabbit.nativeapp.engine.Download
import com.grabbit.nativeapp.engine.Engine
import com.grabbit.nativeapp.engine.EngineException
import com.grabbit.nativeapp.engine.Home
import com.grabbit.nativeapp.engine.Kind
import com.grabbit.nativeapp.engine.Link
import com.grabbit.nativeapp.engine.Message
import com.grabbit.nativeapp.engine.Option
import com.grabbit.nativeapp.engine.Picture
import com.grabbit.nativeapp.engine.Piece
import com.grabbit.nativeapp.engine.Preference
import com.grabbit.nativeapp.engine.ReadLink
import com.grabbit.nativeapp.engine.State
import java.io.File
import java.time.Instant
import java.time.ZoneId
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

private class Made(
    val name: String,
    val kind: Kind,
    val megabytes: Double,
    /** Which of demoPictures, or -1 for none. */
    val picture: Int,
    val percent: Int = 100,
    val speed: Long = 0,
)

private const val SUNSET = 0
private const val HILLS = 1
private const val MARBLE = 2
private const val DUNES = 3
private const val DISC = 4
private const val BEAM = 5

/** Not whole yet, newest first: five moving, two paused, one failed. */
private val underWay = listOf(
    Made("Sunset over the harbour", Kind.VIDEO, 540.0, SUNSET, 62, 8_800_000),
    Made("Making a glass marble", Kind.VIDEO, 450.0, MARBLE, 18, 3_250_000),
    Made("linux-distribution-live.iso", Kind.TORRENT, 2_900.0, -1, 34, 6_100_000),
    Made("Open film collection", Kind.TORRENT, 1_400.0, -1, 71, 1_900_000),
    Made("Northern lights timelapse", Kind.VIDEO, 320.0, HILLS, 7, 2_400_000),
    Made("Desert road, part two", Kind.VIDEO, 512.0, DUNES, 40),
    Made("Bread recipes.zip", Kind.FILE, 96.0, -1, 55),
    Made("Mountain cabin", Kind.PHOTO, 8.4, HILLS, 12),
)

private val whole = listOf(
    Made("Pine hills walk", Kind.VIDEO, 212.0, HILLS),
    Made("Late night mix", Kind.VIDEO, 64.0, DISC),
    Made("field-notes.pdf", Kind.FILE, 3.2, -1),
    Made("Desert road", Kind.VIDEO, 480.0, DUNES),
    Made("First light", Kind.PHOTO, 5.1, BEAM),
    Made("Harbour, day 1", Kind.VIDEO, 96.0, SUNSET),
    Made("Blown glass", Kind.VIDEO, 38.0, MARBLE),
    Made("Forest rain", Kind.VIDEO, 71.0, HILLS),
    Made("Side B", Kind.VIDEO, 58.0, DISC),
    Made("Open film collection, volume 1", Kind.TORRENT, 1_200.0, -1),
    Made("Dunes at noon", Kind.PHOTO, 4.6, DUNES),
)

// One moment for the whole process, so the list does not shuffle when it is made again.
private val startedAt = System.currentTimeMillis()

/**
 * Seconds since 1970 for the nth newest: the first eleven today (the eight under way and three
 * more), six yesterday, then eight a day. Hours are squeezed to fit what there has been of today,
 * so that the headings are the same just after midnight.
 */
private fun addedAt(number: Int): Double {
    val zone = ZoneId.systemDefault()
    val today = Instant.ofEpochMilli(startedAt).atZone(zone).toLocalDate()
    val midnight = today.atStartOfDay(zone).toEpochSecond()
    val now = startedAt / 1000.0
    return when {
        number < 11 -> now - (number + 1) * minOf(3_600.0, (now - midnight) / 12)
        number < 17 -> midnight - 3_600.0 * (number - 10)
        else -> {
            val days = 2 + (number - 17) / 8
            midnight - 86_400.0 * days + 3_600.0 * (20 - (number - 17) % 8)
        }
    }
}

private fun demoSettings(): List<Preference> {
    fun options(vararg pairs: Pair<String, String>) = pairs.map { Option(it.first, it.second) }
    return listOf(
        Preference(
            "android_downloads_at_once", "Downloads", "Downloads at once", "",
            options("1" to "1", "2" to "2", "3" to "3", "4" to "4", "5" to "5"), "3",
        ),
        Preference(
            "wifi_only", "Downloads", "Wi-Fi only",
            "On mobile data, downloads and seeding pause until the phone is on Wi-Fi.", emptyList(), "false",
        ),
        Preference(
            "seed_after_download", "Torrents", "Seed after downloading",
            "Upload to other peers after the download finishes.", emptyList(), "true",
        ),
        Preference(
            "seed_ratio", "Torrents", "Stop seeding at ratio", "",
            options("0.5" to "Half", "1.0" to "1×", "2.0" to "2×", "0.0" to "Always"), "1.0",
        ),
        Preference(
            "video_quality", "Links", "Quality", "Where a new link starts. Your last download changes it.",
            options("best" to "Best available", "1080" to "1080p", "720" to "720p", "audio_mp3" to "Audio only (MP3)"),
            "best",
        ),
        Preference(
            "video_container", "Links", "File type", "For videos. Your last download changes it.",
            options("mp4" to "MP4", "mkv" to "MKV", "any" to "Original"), "mp4",
        ),
    )
}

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
    private var kept = demoSettings()                   // guarded by this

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
        val downloads = List(60) { number ->
            val made = underWay.getOrNull(number) ?: whole[(number - underWay.size) % whole.size]
            val now = when (number) {
                in 0..4 -> State.DOWNLOADING
                5, 6 -> State.PAUSED
                7 -> State.ERROR
                else -> State.COMPLETED
            }
            val done = now == State.COMPLETED
            val total = (made.megabytes * 1024 * 1024).toLong()
            val got = if (done) total else total * made.percent / 100
            // The list of finished ones goes round again, numbered.
            val round = if (done) (number - underWay.size) / whole.size else 0
            Download(
                id = "demo$number",
                name = if (round == 0) made.name else "${round + 1} - ${made.name}",
                kind = made.kind,
                state = now,
                status = if (now == State.ERROR) "Failed" else now.wire.replaceFirstChar { it.uppercase() },
                progress = got.toFloat() / total,
                done = got,
                total = total,
                downSpeed = if (now == State.DOWNLOADING) made.speed else 0,
                upSpeed = 0,
                eta = if (now == State.DOWNLOADING) (total - got) / made.speed else 0,
                seeds = 12,
                connections = if (made.kind == Kind.TORRENT && now == State.DOWNLOADING) 19 else 0,
                finished = done,
                error = if (now == State.ERROR) "403 Forbidden" else "",
                thumbnail = if (made.picture >= 0 && pictures.isNotEmpty()) {
                    pictures[made.picture % pictures.size]
                } else "",
                addedAt = addedAt(number),
            )
        }
        return Home(downloads = downloads, link = Link.READY)
    }

    override suspend fun settings(): List<Preference> = synchronized(this) { kept }

    override suspend fun set(key: String, value: String): List<Preference> = synchronized(this) {
        val found = kept.firstOrNull { it.key == key } ?: throw EngineException("There is no setting $key")
        val allowed = found.options.map { it.key }.ifEmpty { listOf("true", "false") }
        if (value !in allowed) throw EngineException("${found.title} cannot be $value")
        kept = kept.map { if (it.key == key) it.copy(value = value) else it }
        kept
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
                types = listOf(Option("video", "Video"), Option("audio", "Audio"), Option("gif", "GIF"), Option("image", "Frame")),
                duration = 205.0,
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

    override suspend fun preview(link: ReadLink, at: Double): ByteArray? =
        kotlinx.coroutines.withContext(Dispatchers.IO) {
            if (pictures.isEmpty()) null else File(pictures[at.toInt() % pictures.size]).readBytes()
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

private const val WIDE = 640
private const val TALL = 480

/**
 * A few simple scenes saved as files, so the demo has pictures to decode and scroll. What matters
 * in each is in the middle, as a square or a wider slot crops the edges.
 */
fun demoPictures(folder: File): List<String> {
    val scenes = listOf(::sunset, ::hills, ::marble, ::dunes, ::disc, ::beam)
    return scenes.mapIndexed { number, draw ->
        val file = File(folder, "demo-scene-$number.png")
        if (!file.exists()) {
            val bitmap = Bitmap.createBitmap(WIDE, TALL, Bitmap.Config.ARGB_8888)
            draw(Canvas(bitmap))
            file.outputStream().use { bitmap.compress(Bitmap.CompressFormat.PNG, 100, it) }
            bitmap.recycle()
        }
        file.absolutePath
    }
}

private fun flat(colour: Long) = Paint(Paint.ANTI_ALIAS_FLAG).apply { color = colour.toInt() }

private fun shade(top: Float, bottom: Float, from: Long, to: Long) = Paint(Paint.ANTI_ALIAS_FLAG).apply {
    shader = LinearGradient(0f, top, 0f, bottom, from.toInt(), to.toInt(), Shader.TileMode.CLAMP)
}

/** A filled shape through these points, given as x, y, x, y. */
private fun Canvas.shape(paint: Paint, vararg points: Float) {
    val path = Path()
    path.moveTo(points[0], points[1])
    for (i in 2 until points.size step 2) path.lineTo(points[i], points[i + 1])
    path.close()
    drawPath(path, paint)
}

private fun sunset(canvas: Canvas) {
    canvas.drawRect(0f, 0f, 640f, 220f, shade(0f, 220f, 0xFFF3A183, 0xFFEC6F66))
    canvas.drawRect(0f, 220f, 640f, 480f, shade(220f, 480f, 0xFF4B3F72, 0xFF2A2550))
    canvas.drawCircle(425f, 145f, 44f, flat(0xFFFFE3B0))
}

private fun hills(canvas: Canvas) {
    canvas.drawPaint(shade(0f, 480f, 0xFFA8D8EA, 0xFFE8F6EF))
    canvas.shape(flat(0xFF2F6B56), 0f, 190f, 640f, 390f, 640f, 480f, 0f, 480f)
    canvas.shape(flat(0xFF1F4037), 0f, 360f, 640f, 150f, 640f, 480f, 0f, 480f)
}

private fun marble(canvas: Canvas) {
    val colours = intArrayOf(0xFF5B247A.toInt(), 0xFF1BCEDF.toInt(), 0xFF5B247A.toInt())
    val paint = Paint().apply {
        shader = SweepGradient(320f, 290f, colours, null).also {
            it.setLocalMatrix(Matrix().apply { setRotate(-50f, 320f, 290f) })
        }
    }
    canvas.drawPaint(paint)
    canvas.drawCircle(320f, 290f, 42f, flat(0x66FFFFFF))
}

private fun dunes(canvas: Canvas) {
    canvas.drawPaint(shade(0f, 480f, 0xFF355C7D, 0xFFC06C84))
    canvas.shape(flat(0xFFC9A26B), 0f, 315f, 640f, 265f, 640f, 480f, 0f, 480f)
    canvas.drawCircle(200f, 135f, 34f, flat(0xFFFFFFFF))
}

private fun disc(canvas: Canvas) {
    val paint = Paint().apply {
        shader = LinearGradient(80f, 0f, 560f, 480f, 0xFFE96443.toInt(), 0xFF904E95.toInt(), Shader.TileMode.CLAMP)
    }
    canvas.drawPaint(paint)
    canvas.drawCircle(320f, 240f, 180f, flat(0xFF222222))
    canvas.drawCircle(320f, 240f, 92f, flat(0xFFF5D27A))
    canvas.drawCircle(320f, 240f, 36f, flat(0xFF111111))
}

private fun beam(canvas: Canvas) {
    canvas.drawColor(0xFF0B486B.toInt())
    canvas.shape(flat(0xFF3B8D99), 376f, 0f, 640f, 0f, 640f, 480f, 448f, 480f)
    canvas.shape(shade(0f, 480f, 0xFFF56217, 0xFFFFD89B), 264f, 0f, 376f, 0f, 448f, 480f, 180f, 480f)
}
