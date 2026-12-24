package com.grabbit.nativeapp.engine

import android.content.Context
import android.content.Intent
import android.os.SystemClock
import android.util.Log
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineExceptionHandler
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeoutOrNull
import org.json.JSONArray
import org.json.JSONException
import org.json.JSONObject
import java.io.File
import java.io.IOException
import java.util.UUID
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.atomic.AtomicLong

private const val TAG = "GrabbitEngine"

/**
 * The screens' side of the downloader: a copy of the list to draw from, kept
 * up to date from Python every second while a screen is visible, and every
 * action sent across. One coroutine does the talking, in turn; reading a link
 * and asking for files use connections of their own, so neither holds it up.
 *
 * Get it with EngineRepository.get(context), and call setVisible from the
 * activity's onStart and onStop.
 */
class EngineRepository private constructor(private val app: Context) : Engine {
    // One at a time, off the main thread: all the fields below that are not
    // marked otherwise belong to this dispatcher.
    private val scope = CoroutineScope(
        SupervisorJob() + Dispatchers.Default.limitedParallelism(1) +
            CoroutineExceptionHandler { _, e -> Log.e(TAG, "the repository failed at something", e) },
    )
    private val state = MutableStateFlow(Home())
    override val home: StateFlow<Home> = state.asStateFlow()

    private class Command(
        val number: Long,
        /** Means nothing once Python has gone, so is not worth waking it for. */
        val droppable: Boolean,
        val send: suspend (EngineClient) -> Unit,
    )

    private class ReadInfo(val boot: String, val id: Any)

    private val commands = ArrayDeque<Command>()        // guarded by itself
    private val asked = AtomicLong()                    // commands ever made; any thread
    private var sent = 0L                               // the last one Python has had
    private val wake = Channel<Unit>(Channel.CONFLATED)
    private val reads = ConcurrentHashMap<ReadLink, ReadInfo>()
    private val messageNumbers = AtomicLong()

    private var handing: Job? = null                    // main thread only
    private var handed = ""                             // what it is for; main thread only

    @Volatile
    private var visible = false

    @Volatile
    private var launched = 0L

    private var boot = ""
    private var after = 0L                              // the last of Python's messages seen
    private var current = false                         // a snapshot has arrived
    private var saved: List<Download>? = null
    private var savedAt = 0L

    private val cache get() = File(app.cacheDir, "downloads.json")

    init {
        scope.launch {
            load()
            talk()
        }
        scope.launch {
            EngineBus.endpoint.collect { endpoint ->
                // Python leaving as the app comes back: start it now, not after PATIENCE.
                if (endpoint == null && (visible || synchronized(commands) { commands.any { !it.droppable } })) {
                    ensureService()
                }
                wake.trySend(Unit)
            }
        }
        scope.launch { EngineBus.failing.collect { wake.trySend(Unit) } }
    }

    /** Whether a screen of the app can be seen. From the main thread. */
    fun setVisible(visible: Boolean) {
        this.visible = visible
        if (visible) {
            ensureService()
        } else {
            scope.launch { save(force = true) }
        }
        wake.trySend(Unit)
    }

    override suspend fun read(url: String): ReadLink = withContext(Dispatchers.Default) {
        try {
            try {
                connectWhenUp().use { client -> readOn(client, url) }
            } catch (e: IOException) {
                // Once more: Python may have been ending just as we asked.
                Log.i(TAG, "lost the downloader while reading; trying again", e)
                connectWhenUp().use { client -> readOn(client, url) }
            }
        } catch (e: IOException) {
            throw EngineException("The downloader stopped while reading the link")
        } catch (e: JSONException) {
            throw EngineException("The downloader's answer made no sense")
        }
    }

    private suspend fun readOn(client: EngineClient, url: String): ReadLink {
        val result = client.call("read", JSONObject().put("url", url)) as? JSONObject
            ?: throw EngineException("The downloader could not read that link")
        val link = parseReadLink(result)
        // The id goes back exactly as it came, number or string.
        reads[link] = ReadInfo(client.boot, result.opt("id") ?: link.id)
        return link
    }

    override suspend fun preview(link: ReadLink, at: Double): ByteArray? = withContext(Dispatchers.IO) {
        val info = reads[link] ?: return@withContext null
        connectWhenUp().use { client ->
            val current = if (client.boot == info.boot) info else {
                val result = client.call("read", JSONObject().put("url", link.url)) as? JSONObject
                    ?: return@use null
                if (result.optBoolean("failed") || !result.has("duration")) return@use null
                val replacement = ReadInfo(client.boot, result.get("id"))
                if (!reads.replace(link, info, replacement)) return@use null
                replacement
            }
            val args = JSONObject().put("read", current.id).put("at", at)
            val jpeg = client.call("preview", args) as? String ?: return@use null
            android.util.Base64.decode(jpeg, android.util.Base64.DEFAULT)
        }
    }

    override fun download(link: ReadLink, choice: Choice) {
        // Now, from the tap, while Android still allows it.
        val title = link.title.ifEmpty { "Download" }
        ensureService(EngineService.ACTION_FOREGROUND, title)
        // One per tap, so that Python can ignore a request it has already had.
        val token = UUID.randomUUID().toString()
        enqueue { client ->
            val info = reads[link]
            if (info != null && info.boot == client.boot) {
                client.call("choose", chooseParams(info, choice, token))
                reads.remove(link)
            } else {
                // Python has restarted since the link was read, and forgot it.
                scope.launch { chooseAgain(link, choice, title, token) }
            }
        }
    }

    private fun chooseParams(info: ReadInfo, choice: Choice, token: String) =
        JSONObject().put("read", info.id).put("choice", encodeChoice(choice)).put("token", token)

    private suspend fun chooseAgain(link: ReadLink, choice: Choice, title: String, token: String) {
        // Reading takes longer than the service holds the foreground for one request.
        val holding = scope.launch {
            while (true) {
                delay(HOLD_AGAIN)
                ensureService(EngineService.ACTION_FOREGROUND, title)
            }
        }
        try {
            connectWhenUp().use { client ->
                val again = readOn(client, link.url)
                val info = reads.remove(again) ?: return
                client.call("choose", chooseParams(info, choice, token))
            }
            wake.trySend(Unit)
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            Log.w(TAG, "could not queue the link again", e)
            say("Could not start that download. Try the link again.", isError = true)
        } finally {
            holding.cancel()
        }
    }

    override fun forget(link: ReadLink) {
        val info = reads.remove(link) ?: return
        enqueue(droppable = true) { client ->
            if (info.boot == client.boot) client.call("forget", JSONObject().put("read", info.id))
        }
    }

    override fun pause(ids: Collection<String>) {
        val set = ids.toSet()
        act("pause", JSONObject().put("ids", JSONArray(set.toList()))) { paused(it, set) }
    }

    override fun resume(ids: Collection<String>) {
        val set = ids.toSet()
        // As download() does: only now is Android sure to allow the foreground.
        val name = state.value.downloads.firstOrNull { it.id in set }?.name.orEmpty()
        ensureService(EngineService.ACTION_FOREGROUND, name.ifEmpty { "Download" })
        act("resume", JSONObject().put("ids", JSONArray(set.toList()))) { resumed(it, set) }
    }

    override fun remove(ids: Collection<String>, deleteFiles: Boolean) {
        val set = ids.toSet()
        val params = JSONObject().put("ids", JSONArray(set.toList())).put("delete_files", deleteFiles)
        act("remove", params) { removed(it, set) }
    }

    override fun open(id: String) {
        val name = state.value.downloads.firstOrNull { it.id == id }?.name.orEmpty()
        hand("open", listOf(id), name) { Handover.open(app, it) }
    }

    override fun share(ids: Collection<String>) {
        val chosen = state.value.downloads.filter { it.id in ids }
        if (chosen.isEmpty()) return
        val whole = chosen.filter { it.finished }
        if (whole.isEmpty()) {
            say("Only a finished download can be shared", isError = false)
            return
        }
        val name = whole.singleOrNull()?.name ?: "They"
        hand("share", whole.map { it.id }, name) { Handover.share(app, it) }
    }

    override fun dismissMessage(number: Long) {
        state.update { if (it.message?.number == number) it.copy(message = null) else it }
    }

    override suspend fun settings(): List<Preference> = askPreferences("preferences", JSONObject())

    override suspend fun set(key: String, value: String): List<Preference> {
        val result = askPreferences("set_preference", JSONObject().put("key", key).put("value", value))
        // Wi-Fi only may have just held or released everything: look now.
        wake.trySend(Unit)
        return result
    }

    /** On a connection of its own, as open() and share() are. */
    override suspend fun ask(op: String, params: JSONObject): Any? =
        withContext(Dispatchers.Default) {
            try {
                try {
                    connectWhenUp().use { it.call(op, params) }
                } catch (e: IOException) {
                    // Once more, as read() does: asking or setting twice does no harm.
                    Log.i(TAG, "lost the downloader over $op; trying again", e)
                    connectWhenUp().use { it.call(op, params) }
                }
            } catch (e: IOException) {
                throw EngineException("The downloader stopped")
            } catch (e: JSONException) {
                throw EngineException("The downloader's answer made no sense")
            }
        }

    private suspend fun askPreferences(op: String, params: JSONObject): List<Preference> =
        withContext(Dispatchers.Default) {
            val list = ask(op, params) as? JSONArray ?: throw EngineException("The downloader's answer made no sense")
            parsePreferences(list)
        }

    /**
     * Asks Python which files these made, and gives them to Android. One at a time: the same
     * again is ignored while it is under way, anything else takes its place. From the main thread.
     */
    private fun hand(verb: String, ids: List<String>, name: String, give: suspend (List<String>) -> String) {
        val wanted = "$verb $ids"
        if (handing?.isActive == true && handed == wanted) return
        handing?.cancel()
        handed = wanted
        handing = scope.launch {
            var opening = 0L
            val slow = launch {
                delay(SLOW)
                opening = say("Opening…", isError = false)
            }
            var done = false
            try {
                val paths = mutableListOf<String>()
                connectWhenUp().use { client ->
                    for (id in ids) {
                        val found = client.call("files", JSONObject().put("task", id)) as? JSONArray ?: continue
                        for (i in 0 until found.length()) paths.add(found.optString(i))
                    }
                }
                val answer = give(paths)
                done = answer.isEmpty()
                // Name the file itself where there is one, as its kind matters.
                val about = if (answer == Handover.GONE) name else paths.firstOrNull()?.let { File(it).name } ?: name
                handedMessage(answer, about)?.let { say(it, isError = true) }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                Log.w(TAG, "could not hand the files over", e)
                say("Could not get at those files", isError = true)
            } finally {
                slow.cancel()
                if (opening != 0L) dismissMessage(opening)
            }
            // The other app takes a moment to cover this one, and taps still land until it has.
            if (done) delay(COVERING)
        }
    }

    private fun act(op: String, params: JSONObject, show: (List<Download>) -> List<Download>) {
        // Counted before it is shown, so a snapshot already on its way is seen to be stale.
        enqueue { client -> client.call(op, params) }
        state.update { it.copy(downloads = show(it.downloads)) }
    }

    private fun enqueue(droppable: Boolean = false, send: suspend (EngineClient) -> Unit) {
        synchronized(commands) {
            // A droppable one changes nothing on screen and takes no number of its
            // own, or dropping it would leave every snapshot looking stale.
            val number = if (droppable) asked.get() else asked.incrementAndGet()
            commands.addLast(Command(number, droppable, send))
        }
        wake.trySend(Unit)
    }

    /** Answers with the message's number, for dismissMessage(). */
    private fun say(text: String, isError: Boolean): Long {
        val number = messageNumbers.incrementAndGet()
        state.update { it.copy(message = Message(number, text, isError)) }
        return number
    }

    /** Only works while the app is on screen, or the service is already up. */
    private fun ensureService(action: String? = null, title: String? = null) {
        launched = SystemClock.elapsedRealtime()
        try {
            val intent = Intent(app, EngineService::class.java).setAction(action)
            if (title != null) intent.putExtra(EngineService.EXTRA_TITLE, title)
            app.startService(intent)
        } catch (e: RuntimeException) {
            Log.w(TAG, "could not start the downloader", e)
        }
    }

    private fun impatient() = SystemClock.elapsedRealtime() - launched > PATIENCE

    private suspend fun connectWhenUp(): EngineClient {
        ensureService()
        return withTimeoutOrNull(START_TIMEOUT) { awaitClient() }
            ?: throw EngineException("The downloader did not start")
    }

    private suspend fun awaitClient(): EngineClient {
        while (true) {
            val endpoint = EngineBus.endpoint.value
            if (endpoint != null) {
                try {
                    return EngineClient.connect(endpoint)
                } catch (e: IOException) {
                    Log.i(TAG, "not answering yet", e)
                }
            }
            if (visible && impatient()) ensureService()
            delay(RETRY)
        }
    }

    private suspend fun talk() {
        var client: EngineClient? = null
        while (true) {
            try {
                val endpoint = EngineBus.endpoint.value
                if (client != null && client.endpoint != endpoint) {
                    client.close()
                    client = null
                }
                val waiting = synchronized(commands) {
                    if (endpoint == null) commands.removeAll { it.droppable }
                    commands.isNotEmpty()
                }
                if (client == null) {
                    lost()
                    if (!visible && !waiting) {
                        wake.receive()
                        continue
                    }
                    if (endpoint == null) {
                        if (visible && impatient()) ensureService()
                        withTimeoutOrNull(EVERY) { wake.receive() }
                        continue
                    }
                    client = EngineClient.connect(endpoint)
                    if (client.boot != boot) {
                        boot = client.boot
                        after = 0
                    }
                }
                sendCommands(client)
                if (visible) {
                    snapshot(client)
                    withTimeoutOrNull(EVERY) { wake.receive() }
                } else {
                    wake.receive()
                }
            } catch (e: CancellationException) {
                client?.close()
                throw e
            } catch (e: Exception) {
                Log.i(TAG, "lost the downloader", e)
                client?.close()
                client = null
                lost()
                delay(if (visible) RETRY else QUIET_RETRY)
            }
        }
    }

    private suspend fun sendCommands(client: EngineClient) {
        while (true) {
            val command = synchronized(commands) { commands.firstOrNull() } ?: return
            try {
                command.send(client)
            } catch (e: EngineException) {
                say(e.message.orEmpty(), isError = true)
            } catch (e: JSONException) {
                Log.w(TAG, "could not write a request", e)
            }
            // Not reached when the line went down: it stays first in the queue.
            synchronized(commands) { commands.removeFirst() }
            sent = command.number
        }
    }

    private suspend fun snapshot(client: EngineClient) {
        val had = sent
        val result = client.call("snapshot", JSONObject().put("after", after)) as? JSONObject
            ?: throw IOException("no snapshot")
        val snapshot = parseSnapshot(result)
        val notes = snapshot.notes.filter { it.number > after }
        notes.maxOfOrNull { it.number }?.let { after = it }
        // An error must not be hidden by news that came after it.
        val message = (notes.lastOrNull { it.level == "error" } ?: notes.lastOrNull())?.let {
            Message(messageNumbers.incrementAndGet(), it.text, it.level == "error")
        }
        // Stale if anything has been asked for that Python had not had when this was asked.
        state.update { applySnapshot(it, snapshot, stale = asked.get() != had, message = message) }
        current = true
        save(force = false)
    }

    private fun lost() {
        val link = if (EngineBus.failing.value) Link.STOPPED else Link.STARTING
        state.update { it.copy(link = link, downSpeed = 0, upSpeed = 0) }
    }

    private suspend fun load() {
        val list = withContext(Dispatchers.IO) {
            try {
                if (cache.isFile) decodeDownloads(cache.readText()) else null
            } catch (e: Exception) {
                Log.w(TAG, "could not read the kept list", e)
                null
            }
        } ?: return
        saved = list
        state.update { it.copy(downloads = list) }
    }

    /** Keeps the list for the next start: at once when downloads come or go,
     * otherwise only now and then, as progress changes every second. */
    private suspend fun save(force: Boolean) {
        if (!current) return
        val list = state.value.downloads
        if (list === saved) return
        val now = SystemClock.elapsedRealtime()
        val sameIds = saved?.map { it.id } == list.map { it.id }
        if (!force && sameIds && now - savedAt < SAVE_EVERY) return
        saved = list
        savedAt = now
        // Stays on this dispatcher: it is a small file, and two writes cannot cross.
        try {
            val tmp = File(app.cacheDir, "downloads.json.tmp")
            tmp.writeText(encodeDownloads(list))
            if (!tmp.renameTo(cache)) Log.w(TAG, "could not keep the list")
        } catch (e: IOException) {
            Log.w(TAG, "could not keep the list", e)
        }
    }

    companion object {
        private const val EVERY = 1_000L
        private const val RETRY = 250L
        private const val QUIET_RETRY = 2_000L
        // How long to wait for Python before asking Android to start the service again.
        private const val PATIENCE = 12_000L
        // The first start unpacks Python, which takes a while on a slow phone.
        private const val START_TIMEOUT = 90_000L
        private const val SAVE_EVERY = 5_000L
        // Inside the service's hold, so the foreground does not lapse between.
        private const val HOLD_AGAIN = 10_000L
        // Opening or sharing that takes longer than this says so.
        private const val SLOW = 300L
        private const val COVERING = 700L

        @Volatile
        private var instance: EngineRepository? = null

        fun get(context: Context): EngineRepository = instance ?: synchronized(this) {
            instance ?: EngineRepository(context.applicationContext).also { instance = it }
        }
    }
}
