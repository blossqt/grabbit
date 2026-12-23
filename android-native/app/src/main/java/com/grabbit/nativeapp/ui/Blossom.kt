package com.grabbit.nativeapp.ui

import android.content.Context
import android.graphics.Bitmap
import android.os.PowerManager
import android.provider.Settings
import android.util.Log
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.ColorFilter
import androidx.compose.ui.graphics.ColorMatrix
import androidx.compose.ui.graphics.FilterQuality
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.IntSize
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.LocalLifecycleOwner
import androidx.lifecycle.repeatOnLifecycle
import com.grabbit.nativeapp.R
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.util.zip.Inflater
import kotlin.math.roundToInt
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.withContext
import org.json.JSONObject

/**
 * The desktop's weeping cherry with three flowers rather than six, drawn by the same script (Hanami's
 * build/blossoms) and as bright in the dark, read as the desktop's suitebloom.py reads its own:
 * "BLM1", the head's length, a JSON head, then one zlib stream a frame. A frame is a count of
 * colours, the dark ones, the light ones, and a byte a pixel.
 */
internal class BloomFile(private val data: ByteArray) {
    val width: Int
    val height: Int
    val fps: Int
    val frames: Int
    private val starts: IntArray

    init {
        val head = ByteBuffer.wrap(data).order(ByteOrder.LITTLE_ENDIAN)
        require(String(data, 0, 4, Charsets.US_ASCII) == "BLM1") { "not a blossom" }
        val size = head.getInt(4)
        val json = JSONObject(String(data, 8, size, Charsets.UTF_8))
        width = json.getInt("width")
        height = json.getInt("height")
        fps = json.getInt("fps").coerceIn(1, 30)
        val sizes = json.getJSONArray("sizes")
        frames = sizes.length()
        starts = IntArray(frames + 1)
        starts[0] = 8 + size
        for (n in 0 until frames) starts[n + 1] = starts[n] + sizes.getInt(n)
    }

    /** Frame n as ARGB pixels, written into pixels. */
    fun read(n: Int, dark: Boolean, pixels: IntArray, raw: ByteArray, colours: IntArray) {
        val inflater = Inflater()
        val length = try {
            inflater.setInput(data, starts[n], starts[n + 1] - starts[n])
            var got = 0
            while (!inflater.finished() && got < raw.size) {
                val more = inflater.inflate(raw, got, raw.size - got)
                if (more == 0) break
                got += more
            }
            got
        } finally {
            inflater.end()
        }
        val buffer = ByteBuffer.wrap(raw, 0, length).order(ByteOrder.LITTLE_ENDIAN)
        val count = buffer.getShort(0).toInt() and 0xFFFF
        val start = 2 + 8 * count
        require(length == start + width * height) { "a frame of $length bytes" }
        val offset = if (dark) 2 else 2 + 4 * count
        for (i in 0 until count) colours[i] = buffer.getInt(offset + 4 * i)
        for (i in pixels.indices) pixels[i] = colours[raw[start + i].toInt() and 0xFF]
    }
}

// A little stronger than the desktop's, as the user asked for flowers that are easier to see.
private val Vivid = ColorFilter.colorMatrix(ColorMatrix().apply { setToSaturation(1.2f) })

/**
 * The flowers, moving gently while moving() is true, the app is in front, Android's animations are
 * on and battery saver is off. Otherwise they hold still and cost nothing. Give it a width; the
 * height follows. Only a drawing: nothing to touch or to a screen reader.
 */
@Composable
fun Blossom(modifier: Modifier = Modifier, moving: () -> Boolean = { true }) {
    val context = LocalContext.current.applicationContext
    val dark = LocalHanami.current.dark
    val owner = LocalLifecycleOwner.current
    val mayMove by rememberUpdatedState(moving)
    // Two pictures in turn, so the one on screen is never the one being written.
    // It starts from what was shown last, so scrolling back up to it never shows a gap.
    var shown by remember(dark) { mutableStateOf(Flowers.last[dark]) }

    LaunchedEffect(dark, owner) {
        val file = withContext(Dispatchers.IO) { Flowers.get(context) } ?: return@LaunchedEffect
        // Per player: adjacent pager tabs may decode concurrently. Reuse the
        // index buffer and palette without sharing writable data between tabs.
        val pixels = IntArray(file.width * file.height)
        val raw = ByteArray(2 + 8 * 256 + pixels.size)
        val colours = IntArray(256)
        val pair = Array(2) { Bitmap.createBitmap(file.width, file.height, Bitmap.Config.ARGB_8888) }
        var turn = 0
        suspend fun show(n: Int) {
            val next = pair[turn]
            turn = 1 - turn
            withContext(Dispatchers.Default) {
                file.read(n, dark, pixels, raw, colours)
                next.setPixels(pixels, 0, file.width, 0, 0, file.width, file.height)
            }
            shown = next.asImageBitmap().also { Flowers.last[dark] = it }
        }
        show(Flowers.frame)
        owner.lifecycle.repeatOnLifecycle(Lifecycle.State.RESUMED) {
            while (true) {
                if (mayMove() && allowed(context)) {
                    Flowers.frame = (Flowers.frame + 1) % file.frames
                    show(Flowers.frame)
                    delay(1000L / file.fps)
                } else {
                    delay(500)
                }
            }
        }
    }

    Canvas(modifier.aspectRatio(Flowers.WIDTH / Flowers.HEIGHT)) {
        shown?.let {
            drawImage(
                it,
                dstSize = IntSize(size.width.roundToInt(), size.height.roundToInt()),
                colorFilter = Vivid,
                // Pixel art: its squares stay sharp.
                filterQuality = FilterQuality.None,
            )
        }
    }
}

private fun allowed(context: Context): Boolean {
    val power = context.getSystemService(Context.POWER_SERVICE) as PowerManager
    val scale = Settings.Global.getFloat(context.contentResolver, Settings.Global.ANIMATOR_DURATION_SCALE, 1f)
    return !power.isPowerSaveMode && scale > 0f
}

/** The file, read once for the whole app, and where the flowers have got to (main thread only). */
private object Flowers {
    // The file's own size, so the room for it is right before it has been read.
    const val WIDTH = 238f
    const val HEIGHT = 238f

    var frame = 0
    val last = HashMap<Boolean, ImageBitmap>()

    @Volatile
    private var file: BloomFile? = null

    fun get(context: Context): BloomFile? = file ?: try {
        BloomFile(context.resources.openRawResource(R.raw.blossom).use { it.readBytes() }).also { file = it }
    } catch (error: Exception) {
        Log.w("Grabbit", "no flowers", error)
        null
    }
}
