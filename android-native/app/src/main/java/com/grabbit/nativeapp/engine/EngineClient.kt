package com.grabbit.nativeapp.engine

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.asExecutor
import kotlinx.coroutines.suspendCancellableCoroutine
import org.json.JSONException
import org.json.JSONObject
import java.io.BufferedReader
import java.io.Closeable
import java.io.IOException
import java.net.InetSocketAddress
import java.net.Socket

/**
 * One connection to Python's socket, one request at a time. Cancelling a call
 * closes the socket, which is how Python learns the answer is not wanted.
 *
 * IOException means the line is gone; EngineException that Python said no.
 */
internal class EngineClient private constructor(
    val endpoint: Endpoint,
    private val socket: Socket,
    private val reader: BufferedReader,
    /** Tells one run of Python from the next. */
    val boot: String,
) : Closeable {
    private var number = 0L

    suspend fun call(op: String, params: JSONObject = JSONObject()): Any? = interruptible(socket) {
        val id = ++number
        val request = JSONObject()
        for (key in params.keys()) request.put(key, params.get(key))
        request.put("id", id).put("op", op)
        write(socket, request)
        var reply: JSONObject
        do {
            reply = read(reader)
        } while (reply.optLong("id", -1L) != id)
        if (!reply.optBoolean("ok", false)) {
            throw EngineException(reply.text("error").ifEmpty { "It failed" })
        }
        reply.opt("result")
    }

    override fun close() = closeQuietly(socket)

    companion object {
        // Python is on this phone: anything slower than this is not Python.
        private const val HELLO_TIMEOUT = 3_000
        // Reading a link can take a long time; this only catches a hung line.
        private const val ANSWER_TIMEOUT = 300_000

        suspend fun connect(endpoint: Endpoint): EngineClient {
            val socket = Socket()
            return interruptible(socket) {
                try {
                    socket.connect(InetSocketAddress("127.0.0.1", endpoint.port), HELLO_TIMEOUT)
                    socket.soTimeout = HELLO_TIMEOUT
                    val reader = socket.getInputStream().bufferedReader()
                    write(socket, JSONObject().put("secret", endpoint.secret))
                    val hello = read(reader)
                    if (!hello.optBoolean("ok", false)) throw IOException("not the downloader")
                    socket.soTimeout = ANSWER_TIMEOUT
                    EngineClient(endpoint, socket, reader, hello.text("boot"))
                } catch (e: Exception) {
                    closeQuietly(socket)
                    throw e
                }
            }
        }

        private fun write(socket: Socket, message: JSONObject) {
            val stream = socket.getOutputStream()
            stream.write((message.toString() + "\n").toByteArray())
            stream.flush()
        }

        private fun read(reader: BufferedReader): JSONObject {
            val line = reader.readLine() ?: throw IOException("the downloader closed the connection")
            return try {
                JSONObject(line)
            } catch (e: JSONException) {
                throw IOException("not a message", e)
            }
        }

        private fun closeQuietly(socket: Socket) {
            try {
                socket.close()
            } catch (ignored: IOException) {
                // Nothing to do about a socket that will not close.
            }
        }

        /** Blocking socket work that cancellation can break out of. */
        private suspend fun <T> interruptible(socket: Socket, block: () -> T): T =
            suspendCancellableCoroutine { continuation ->
                continuation.invokeOnCancellation { closeQuietly(socket) }
                Dispatchers.IO.asExecutor().execute {
                    // Ignored if already cancelled.
                    continuation.resumeWith(runCatching(block))
                }
            }
    }
}
