package com.grabbit.nativeapp.engine

import android.content.Context
import android.util.Log
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.channels.ReceiveChannel
import org.json.JSONException
import org.json.JSONObject
import java.io.File
import java.io.IOException
import java.util.concurrent.Executors
import java.util.concurrent.RejectedExecutionException
import java.util.concurrent.TimeUnit
import kotlin.concurrent.thread

private const val TAG = "GrabbitPython"

/** What Python says on stdout (PROTOCOL.md). */
internal sealed interface PyEvent {
    data class Ready(val port: Int, val secret: String) : PyEvent
    data class Show(val title: String, val text: String, val percent: Int, val seeding: Boolean) : PyEvent
    data object Hide : PyEvent
    data class Index(val paths: List<String>) : PyEvent
    data object Bye : PyEvent
}

/** null for a line that is not an event. */
internal fun parseEvent(line: String): PyEvent? {
    val json = try {
        JSONObject(line)
    } catch (e: JSONException) {
        return null
    }
    return when (json.text("event")) {
        "ready" -> {
            val port = json.optInt("port", 0)
            if (port > 0) PyEvent.Ready(port, json.text("secret")) else null
        }
        "show" -> PyEvent.Show(
            json.text("title"), json.text("text"),
            json.optInt("percent", -1), json.optBoolean("seeding", false),
        )
        "hide" -> PyEvent.Hide
        "index" -> {
            val paths = json.optJSONArray("paths")
            PyEvent.Index(if (paths == null) emptyList() else List(paths.length()) { paths.optString(it) })
        }
        "bye" -> PyEvent.Bye
        else -> null
    }
}

/** One run of the Python downloader, a program of its own with pipes to us. */
internal class PythonProcess private constructor(private val process: Process) {
    private val incoming = Channel<PyEvent>(Channel.UNLIMITED)

    /** Closed once the program has ended. */
    val events: ReceiveChannel<PyEvent> get() = incoming

    // Writes go through one thread of their own: a full pipe must not stall the main one.
    private val writer = Executors.newSingleThreadExecutor()

    private fun listen() {
        val out = thread(name = "python-stdout", isDaemon = true) {
            try {
                process.inputStream.bufferedReader().forEachLine { line ->
                    val event = parseEvent(line)
                    if (event != null) incoming.trySend(event) else Log.w(TAG, "not an event: ${line.take(200)}")
                }
            } catch (e: IOException) {
                Log.i(TAG, "stdout closed", e)
            }
        }
        // stderr has to be read, or Python blocks once the pipe is full.
        thread(name = "python-stderr", isDaemon = true) {
            try {
                process.errorStream.bufferedReader().forEachLine { Log.i(TAG, it) }
            } catch (e: IOException) {
                Log.i(TAG, "stderr closed", e)
            }
        }
        // A program Python started can hold its stdout open after it has gone,
        // so the end of the process counts too, not only the end of the pipe.
        thread(name = "python-exit", isDaemon = true) {
            try {
                val code = process.waitFor()
                out.join(2000)
                Log.i(TAG, "the downloader ended ($code)")
            } catch (e: InterruptedException) {
                Log.w(TAG, "stopped waiting for the downloader", e)
            } finally {
                incoming.close()
            }
        }
    }

    fun send(message: JSONObject) {
        val line = (message.toString() + "\n").toByteArray()
        try {
            writer.execute {
                try {
                    process.outputStream.write(line)
                    process.outputStream.flush()
                } catch (e: IOException) {
                    Log.w(TAG, "could not tell the downloader", e)
                }
            }
        } catch (e: RejectedExecutionException) {
            Log.i(TAG, "already closing", e)
        }
    }

    /** End of file tells Python to save and stop. */
    fun closeInput() {
        try {
            writer.execute {
                try {
                    process.outputStream.close()
                } catch (e: IOException) {
                    Log.i(TAG, "stdin already closed", e)
                }
            }
        } catch (e: RejectedExecutionException) {
            return
        }
        writer.shutdown()
    }

    /** Blocks until it has ended, and ends it by force if it takes too long. */
    fun finish(timeoutMillis: Long) {
        try {
            if (!process.waitFor(timeoutMillis, TimeUnit.MILLISECONDS)) process.destroyForcibly()
        } catch (e: InterruptedException) {
            process.destroyForcibly()
        }
    }

    fun kill() {
        process.destroyForcibly()
    }

    companion object {
        /** Needs PythonHome.ensure() to have run. */
        fun start(context: Context): PythonProcess {
            val files = context.filesDir
            val lib = context.applicationInfo.nativeLibraryDir
            val home = File(files, "python")
            val cache = context.cacheDir.absolutePath
            val builder = ProcessBuilder(
                File(lib, "libpythonbin.so").absolutePath,
                File(home, "app/native_main.py").absolutePath,
            ).directory(files)
            builder.environment().apply {
                put("GRABBIT_FILES", files.absolutePath)
                put("GRABBIT_CACHE", cache)
                put("GRABBIT_LIB", lib)
                put("GRABBIT_EXTERNAL", context.getExternalFilesDir(null)?.absolutePath.orEmpty())
                put("PYTHONHOME", home.absolutePath)
                put("TMPDIR", cache)
                put("HOME", files.absolutePath)
                put("LD_LIBRARY_PATH", lib)
                // Events must not sit in a buffer.
                put("PYTHONUNBUFFERED", "1")
            }
            return PythonProcess(builder.start()).also { it.listen() }
        }
    }
}
