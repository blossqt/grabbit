package com.grabbit.nativeapp.engine

import android.content.Context
import android.content.pm.PackageInstaller
import android.os.Build
import android.util.Log
import androidx.core.content.pm.PackageInfoCompat
import com.grabbit.nativeapp.BuildConfig
import java.io.File
import java.io.FileOutputStream
import java.io.IOException
import java.net.HttpURLConnection
import java.net.URL
import java.security.MessageDigest
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancelAndJoin
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.delay
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import org.json.JSONArray

// The early version's releases are marked as such, with tags of their own. The stable build's are
// the ordinary ones, tagged v<x.y.z>, which also carry the Windows app.
private const val REPO = "blossqt/grabbit"
private const val TAG = "native-v0.1."
private val STABLE_TAG = Regex("""v\d+\.\d+\.\d+""")
private val STABLE_APK = Regex("""Grabbit-((\d{1,3})\.(\d{1,2})\.(\d{1,2}))-arm64\.apk""")
private const val DOWNLOADS = "https://github.com/$REPO/releases/download/"

// Some networks slow each connection to a crawl after about 20 MB, so no connection carries much.
private const val PIECE = 8L * 1024 * 1024
private const val SLOW_WINDOW = 10_000L
private const val SLOW_BYTES = 20L * 1024 * 10
private const val TRIES = 6
private const val CHECK_EVERY = 6L * 60 * 60 * 1000

internal data class Release(
    /** The APK's version code. */
    val number: Int,
    val page: String,
    val apk: String,
    val size: Long,
    /** From GitHub's own digest of the APK; where it gives none, [sumUrl] has it. */
    val sha256: String?,
    val sumUrl: String?,
    val dm: String?,
    val dmSize: Long,
    /** The APK's version name, as in its file's name. */
    val version: String = "0.1.$number",
)

/**
 * The newest release with an APK later than the installed one, from GitHub's list: an early
 * version's, or with [stable] an ordinary one's.
 */
internal fun newerRelease(json: String, installed: Int, stable: Boolean = false): Release? {
    val list = JSONArray(json)
    return (0 until list.length()).map { list.getJSONObject(it) }.mapNotNull { one ->
        val tag = one.optString("tag_name")
        if (one.optBoolean("draft")) return@mapNotNull null
        if (stable && (one.optBoolean("prerelease") || !STABLE_TAG.matches(tag))) return@mapNotNull null
        val assets = one.optJSONArray("assets") ?: return@mapNotNull null
        val files = (0 until assets.length()).map { assets.getJSONObject(it) }
            .filter { it.optString("browser_download_url").startsWith(DOWNLOADS) }
            .associateBy { it.optString("name") }
        val (version, number) = (if (stable) stableVersion(files.keys) else earlyVersion(tag))
            ?: return@mapNotNull null
        if (number <= installed) return@mapNotNull null
        val name = "Grabbit-$version-arm64"
        val apk = files["$name.apk"] ?: return@mapNotNull null
        val size = apk.optLong("size")
        val digest = apk.optString("digest").removePrefix("sha256:").lowercase().takeIf(::isSha256)
        val sum = files["$name.apk.sha256"]?.optString("browser_download_url")
        // What cannot be checked is not installed.
        if (size <= 0 || digest == null && sum == null) return@mapNotNull null
        val dm = files["$name.dm"]
        Release(
            number, "https://github.com/$REPO/releases/tag/$tag", apk.optString("browser_download_url"),
            size, digest, sum, dm?.optString("browser_download_url"), dm?.optLong("size") ?: 0, version,
        )
    }.maxByOrNull { it.number }
}

/** An early version's name and code, from its tag. */
private fun earlyVersion(tag: String): Pair<String, Int>? {
    if (!tag.startsWith(TAG)) return null
    val number = tag.removePrefix(TAG).toIntOrNull() ?: return null
    return "0.1.$number" to number
}

/**
 * A stable APK's name and code, from its file's name and not the tag: a release that changes only
 * the Windows app carries the last APK as it was. The code is worked out as in build.gradle.kts.
 */
private fun stableVersion(files: Set<String>): Pair<String, Int>? =
    files.mapNotNull { STABLE_APK.matchEntire(it) }.map {
        val (version, major, minor, patch) = it.destructured
        version to 200_000_000 + major.toInt() * 10_000 + minor.toInt() * 100 + patch.toInt()
    }.maxByOrNull { it.second }

private fun isSha256(text: String) = text.length == 64 && text.all { it in '0'..'9' || it in 'a'..'f' }

/** The last byte to ask for, when [from] bytes of [size] are here. */
internal fun rangeEnd(from: Long, size: Long): Long = minOf(from + PIECE, size) - 1

/** Whether a Content-Range is for the very bytes asked for, of a file of the size expected. */
internal fun rangeMatches(header: String?, from: Long, to: Long, size: Long): Boolean =
    header?.trim() == "bytes $from-$to/$size"

internal sealed interface UpdateState {
    data object Idle : UpdateState
    data object Checking : UpdateState
    data object UpToDate : UpdateState
    data class Available(val release: Release, val note: String = "") : UpdateState
    data class Downloading(val release: Release, val percent: Int) : UpdateState
    /** Handed to Android, which asks. */
    data class Asking(val release: Release) : UpdateState
    /** [release] is null when it was the check that failed. */
    data class Failed(val message: String, val release: Release?) : UpdateState
}

/** The later version there is, whatever is being done about it. */
internal val UpdateState.release: Release?
    get() = when (val state = this) {
        is UpdateState.Available -> state.release
        is UpdateState.Downloading -> state.release
        is UpdateState.Asking -> state.release
        is UpdateState.Failed -> state.release
        else -> null
    }

/** Looking for a later version, fetching it and handing it over. Outlives the Settings page. */
internal object Updates {
    private const val LOG = "GrabbitUpdates"
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private val flow = MutableStateFlow<UpdateState>(UpdateState.Idle)
    val state: StateFlow<UpdateState> = flow.asStateFlow()
    private var checking: Job? = null
    private var downloading: Job? = null

    private fun folder(context: Context) = File(context.cacheDir, "updates")

    /** [quiet] is the look taken by itself: not often, and nothing said if it fails. */
    fun check(context: Context, quiet: Boolean) {
        val now = flow.value
        if (now is UpdateState.Checking || now is UpdateState.Downloading || now is UpdateState.Asking) return
        if (quiet && (now !is UpdateState.Idle || checking?.isActive == true)) return
        val app = context.applicationContext
        val kept = app.getSharedPreferences("updates", Context.MODE_PRIVATE)
        val time = System.currentTimeMillis()
        // A half-fetched update is worth asking about again at once.
        val half = folder(app).list()?.any { it.endsWith(".part") } == true
        if (quiet && !half && time - kept.getLong("checked", 0) in 0 until CHECK_EVERY) return
        checking?.cancel()
        if (!quiet) flow.value = UpdateState.Checking
        checking = scope.launch {
            val next = try {
                val newer = newerRelease(
                    // Early versions are many, and must not push the stable ones off the page.
                    fetch("https://api.github.com/repos/$REPO/releases?per_page=${if (BuildConfig.STABLE) 100 else 50}"),
                    BuildConfig.VERSION_CODE,
                    BuildConfig.STABLE,
                )
                ensureActive()
                if (newer == null) {
                    // Only this answer can wait: one that failed, or found something, is asked for again.
                    kept.edit().putLong("checked", time).apply()
                    folder(app).deleteRecursively()
                    UpdateState.UpToDate
                } else UpdateState.Available(newer)
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                Log.w(LOG, "could not check", e)
                if (quiet) return@launch
                UpdateState.Failed("Could not check for updates. Check your connection and try again.", null)
            }
            // A quiet look never talks over something the person has since started.
            flow.update { if (!quiet || it is UpdateState.Idle) next else it }
        }
    }

    /** Fetches what is not here yet, checks it and hands it to Android. */
    fun update(context: Context, release: Release) {
        if (flow.value is UpdateState.Downloading) return
        val app = context.applicationContext
        val previous = downloading
        checking?.cancel()
        flow.value = UpdateState.Downloading(release, 0)
        downloading = scope.launch {
            previous?.cancelAndJoin() // two must never write one file
            try {
                val (apk, dm) = download(app, release)
                ensureActive()
                Prepare.ended = { status ->
                    flow.value = when (status) {
                        PackageInstaller.STATUS_FAILURE_ABORTED -> UpdateState.Available(release, "Not installed.")
                        PackageInstaller.STATUS_FAILURE_STORAGE ->
                            UpdateState.Failed("There is not enough free space to install it.", release)
                        else -> UpdateState.Failed("Android could not install it.", release)
                    }
                }
                flow.value = UpdateState.Asking(release)
                if (!Prepare.install(app, apk, dm)) {
                    flow.value = UpdateState.Failed("Could not hand it to Android. Check your free space.", release)
                }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Damaged) {
                flow.value = UpdateState.Failed("The download was damaged, so it was removed.", release)
            } catch (e: Exception) {
                ensureActive() // a cancelled one has nothing to say
                Log.w(LOG, "could not update", e)
                flow.value = UpdateState.Failed(
                    "The download stopped. Check your connection and free space, then try again. " +
                        "It goes on from where it was.",
                    release,
                )
            }
        }
    }

    /** Stops the download; what is here is kept for next time. */
    fun cancel() {
        val now = flow.value as? UpdateState.Downloading ?: return
        downloading?.cancel()
        flow.value = UpdateState.Available(now.release)
    }

    private class Damaged : IOException()

    private suspend fun download(context: Context, release: Release): Pair<File, ByteArray?> {
        val folder = folder(context)
        folder.mkdirs()
        val name = "Grabbit-${release.version}-arm64"
        folder.listFiles()?.filterNot { it.name.startsWith("$name.") }?.forEach { it.delete() }

        val apk = File(folder, "$name.apk")
        if (!apk.exists()) {
            val part = File(folder, "$name.apk.part")
            fill(release.apk, part, release.size) { done ->
                val percent = (done * 100 / release.size).toInt()
                flow.update { if (it is UpdateState.Downloading) UpdateState.Downloading(release, percent) else it }
            }
            if (!part.renameTo(apk)) throw IOException("could not rename")
        }
        val wanted = release.sha256
            ?: fetch(release.sumUrl ?: throw Damaged()).trim().take(64).lowercase()
        val info = context.packageManager.getPackageArchiveInfo(apk.path, 0)
        if (apk.length() != release.size || sha256(apk) != wanted || info == null ||
            info.packageName != context.packageName ||
            PackageInfoCompat.getLongVersionCode(info) <= BuildConfig.VERSION_CODE
        ) {
            apk.delete()
            throw Damaged()
        }

        // The profile only saves a wait later: the update goes on without it.
        val url = release.dm
        if (url == null || release.dmSize <= 0 || Build.VERSION.SDK_INT < 31) return apk to null
        val dm = File(folder, "$name.dm")
        return apk to try {
            if (dm.length() != release.dmSize) fill(url, dm, release.dmSize) {}
            dm.readBytes()
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            Log.w(LOG, "no profile", e)
            null
        }
    }

    /** Appends to [part] until it is [size] long, a piece to a connection. */
    private suspend fun fill(url: String, part: File, size: Long, progress: (Long) -> Unit) {
        if (part.length() > size) part.delete()
        var failures = 0
        while (part.length() < size) {
            currentCoroutineContext().ensureActive()
            val had = part.length()
            progress(had)
            try {
                piece(url, part, had, size, progress)
                failures = 0
            } catch (e: IOException) {
                Log.w(LOG, "a piece stopped", e)
                // One that brought something is no reason to give up.
                if (part.length() > had) failures = 0 else if (++failures >= TRIES) throw e
                delay(1000L * failures)
            }
        }
    }

    private suspend fun piece(url: String, part: File, from: Long, size: Long, progress: (Long) -> Unit) {
        val job = currentCoroutineContext()
        val to = rangeEnd(from, size)
        val connection = open(url)
        try {
            connection.setRequestProperty("Range", "bytes=$from-$to")
            connection.setRequestProperty("Accept-Encoding", "identity")
            val whole = when (connection.responseCode) {
                206 -> {
                    if (!rangeMatches(connection.getHeaderField("Content-Range"), from, to, size)) {
                        throw IOException("not the bytes asked for")
                    }
                    false
                }
                200 -> true // no ranges here: it all comes again, from the start
                else -> throw IOException("answer ${connection.responseCode}")
            }
            var done = if (whole) 0L else from
            val end = if (whole) size else to + 1
            connection.inputStream.use { input ->
                FileOutputStream(part, !whole).use { out ->
                    val buffer = ByteArray(64 * 1024)
                    var since = System.nanoTime()
                    var then = done
                    while (done < end) {
                        job.ensureActive()
                        val read = input.read(buffer, 0, minOf(buffer.size.toLong(), end - done).toInt())
                        if (read < 0) throw IOException("ended early")
                        out.write(buffer, 0, read)
                        done += read
                        progress(done)
                        if ((System.nanoTime() - since) / 1_000_000 >= SLOW_WINDOW) {
                            // Starting over would only lose ground where the whole file comes at once.
                            if (!whole && done - then < SLOW_BYTES) throw IOException("too slow")
                            since = System.nanoTime()
                            then = done
                        }
                    }
                }
            }
        } finally {
            connection.disconnect()
        }
    }

    private fun open(url: String): HttpURLConnection {
        val connection = URL(url).openConnection() as HttpURLConnection
        connection.connectTimeout = 10_000
        connection.readTimeout = 10_000
        connection.setRequestProperty("User-Agent", "Grabbit-Native")
        connection.setRequestProperty("Connection", "close")
        return connection
    }

    private fun fetch(url: String): String {
        val connection = open(url)
        try {
            if (connection.responseCode != 200) throw IOException("answer ${connection.responseCode}")
            return connection.inputStream.bufferedReader().use { it.readText() }
        } finally {
            connection.disconnect()
        }
    }

    private fun sha256(file: File): String {
        val digest = MessageDigest.getInstance("SHA-256")
        file.inputStream().use { input ->
            val buffer = ByteArray(1 shl 16)
            while (true) {
                val read = input.read(buffer)
                if (read < 0) break
                digest.update(buffer, 0, read)
            }
        }
        return digest.digest().joinToString("") { "%02x".format(it) }
    }
}
