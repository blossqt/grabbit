package com.grabbit.nativeapp.engine

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Intent
import android.content.pm.ServiceInfo
import android.media.MediaScannerConnection
import android.net.ConnectivityManager
import android.net.Network
import android.net.NetworkCapabilities
import android.os.Build
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.os.PowerManager
import android.os.SystemClock
import android.util.Log
import com.grabbit.nativeapp.BuildConfig
import com.grabbit.nativeapp.ui.noteRealDownload
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineExceptionHandler
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.NonCancellable
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.delay
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeoutOrNull
import org.json.JSONObject

private const val TAG = "GrabbitDownloads"

/** Where the running Python listens. */
internal data class Endpoint(val port: Int, val secret: String)

/** What the service tells the repository; both live in the app's one process. */
internal object EngineBus {
    val endpoint = MutableStateFlow<Endpoint?>(null)

    /** Python keeps dying as it starts. */
    val failing = MutableStateFlow(false)
}

/**
 * Keeps the Python downloader running, and Android letting it: in the
 * foreground with a progress notification and a wake lock whenever Python says
 * something is moving. It is not tied to any screen, so swiping Grabbit away
 * leaves the downloads running.
 *
 * Nothing here may throw into Android: that would end the process, and the
 * downloads with it. Everything below runs on the main thread unless it says.
 */
class EngineService : Service() {
    private val scope = CoroutineScope(
        SupervisorJob() + Dispatchers.Main.immediate +
            CoroutineExceptionHandler { _, e -> Log.e(TAG, "the service failed at something", e) },
    )
    private var runner: Job? = null
    private var python: PythonProcess? = null
    private val retryNow = Channel<Unit>(Channel.CONFLATED)
    private var lastStartId = 0
    private var destroyed = false
    private var failures = 0

    private var foreground = false
    private var holdUntil = 0L
    private var holdJob: Job? = null
    private var placeholder = false     // in the foreground with nothing from Python to show yet
    private var hidePending = false     // Python said hide while we were holding on

    private var wakeLock: PowerManager.WakeLock? = null
    private var online = true
    private var unmetered = true
    private var watching = false

    private val networkCallback = object : ConnectivityManager.NetworkCallback() {
        override fun onCapabilitiesChanged(network: Network, networkCapabilities: NetworkCapabilities) {
            network(
                networkCapabilities.hasCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET),
                networkCapabilities.hasCapability(NetworkCapabilities.NET_CAPABILITY_NOT_METERED),
            )
        }

        override fun onLost(network: Network) {
            network(false, false)
        }
    }

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onCreate() {
        super.onCreate()
        watchNetwork()
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        try {
            lastStartId = startId
            if (intent?.action == ACTION_FOREGROUND) {
                expect(intent.getStringExtra(EXTRA_TITLE))
                if (!foreground && intent.getBooleanExtra(EXTRA_BOOT, false)) {
                    stopSelfResult(startId)
                    return START_NOT_STICKY
                }
                if (!intent.getBooleanExtra(EXTRA_BOOT, false)) noteRealDownload(this)
            }
            // A null intent is Android restarting us: start Python too, and it
            // ends itself if it finds nothing to do.
            if (runner?.isActive != true) {
                failures = 0
                runner = scope.launch { keepRunning() }
            } else {
                retryNow.trySend(Unit)
            }
        } catch (e: RuntimeException) {
            Log.e(TAG, "could not start the downloader", e)
        }
        // Sticky: swiped away or killed for memory, it comes back and carries on.
        return START_STICKY
    }

    private suspend fun keepRunning() {
        var wait = FIRST_WAIT
        while (true) {
            val began = SystemClock.elapsedRealtime()
            var byeAt: Int? = null
            var child: PythonProcess? = null
            try {
                withContext(Dispatchers.IO) {
                    // Two Pythons must never share the download list.
                    leaving?.finish(LEAVE_TIMEOUT)
                    leaving = null
                    // What the app this one replaced left behind: first, for the room it takes.
                    if (BuildConfig.STABLE) OldGrabbit.clear(applicationContext)
                    PythonHome.ensure(applicationContext)
                }
                // Forking is slow enough to stay off the main thread. Not cancellable,
                // so a process that was started is never left with no owner.
                val running = withContext(NonCancellable) {
                    val started = withContext(Dispatchers.IO) { PythonProcess.start(applicationContext) }
                    if (destroyed) retire(started) else python = started
                    started
                }
                currentCoroutineContext().ensureActive()
                child = running
                sendNetwork()
                sendForeground()
                for (event in running.events) {
                    try {
                        if (event is PyEvent.Bye) {
                            byeAt = lastStartId
                            EngineBus.endpoint.value = null
                            // It said it is going; do not wait for ever if it does not.
                            scope.launch(Dispatchers.IO) { running.finish(LEAVE_TIMEOUT) }
                        } else {
                            handle(event)
                        }
                    } catch (e: RuntimeException) {
                        Log.w(TAG, "could not do what the downloader asked", e)
                    }
                }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                Log.e(TAG, "could not run the downloader", e)
            }
            EngineBus.endpoint.value = null
            python = null
            child?.let { retire(it) }

            if (byeAt != null) {
                // Still in the foreground if a download was tapped meanwhile; onDestroy leaves it.
                // False when a start arrived since the goodbye: someone wants it again.
                if (stopSelfResult(byeAt)) return
                continue
            }

            if (SystemClock.elapsedRealtime() - began > STEADY) {
                failures = 0
                wait = FIRST_WAIT
            }
            failures++
            if (failures >= FAILING) {
                EngineBus.failing.value = true
                // No wake lock and notification for something that will not start.
                leaveForeground()
            }
            if (failures >= GIVE_UP && !foreground) {
                // The app starts us again when it is next on screen.
                stopSelf()
                return
            }
            if (withTimeoutOrNull(wait) { retryNow.receive() } == null) {
                wait = (wait * 2).coerceAtMost(LONGEST_WAIT)
            }
        }
    }

    private fun handle(event: PyEvent) {
        when (event) {
            is PyEvent.Ready -> {
                EngineBus.failing.value = false
                EngineBus.endpoint.value = Endpoint(event.port, event.secret)
                // Unpacking may have used up the hold; give the download its time.
                if (placeholder) hold()
            }
            is PyEvent.Show -> {
                placeholder = false
                hidePending = false
                show(event.title, event.text, event.percent, event.seeding)
                sendForeground()
            }
            PyEvent.Hide -> {
                if (foreground && SystemClock.elapsedRealtime() < holdUntil) {
                    hidePending = true
                } else {
                    leaveForeground()
                }
                sendForeground()
            }
            is PyEvent.Index -> index(event.paths)
            PyEvent.Bye -> Unit     // dealt with where the events are read
        }
    }

    /** A download was just asked for, from a tap: into the foreground now,
     * while the app is certainly on screen and Android allows it. */
    private fun expect(title: String?) {
        if (!foreground) {
            placeholder = show(title.orEmpty(), "Starting", -1, false)
            sendForeground()
        }
        hold()
    }

    private fun hold() {
        holdUntil = SystemClock.elapsedRealtime() + HOLD
        holdJob?.cancel()
        holdJob = scope.launch {
            delay(HOLD)
            // Still unpacking or starting: Ready holds again, so the download gets its chance.
            if (EngineBus.endpoint.value == null && !EngineBus.failing.value) return@launch
            if (placeholder || hidePending) {
                leaveForeground()
                sendForeground()
            }
        }
    }

    /** True when the notification is up and we are in the foreground. */
    private fun show(title: String, text: String, percent: Int, seeding: Boolean): Boolean {
        try {
            val notification = build(title, text, percent, seeding)
            if (foreground) {
                getSystemService(NotificationManager::class.java).notify(NOTIFICATION, notification)
            } else {
                if (Build.VERSION.SDK_INT >= 34) {
                    // specialUse has no daily limit, unlike dataSync.
                    startForeground(NOTIFICATION, notification, ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE)
                } else {
                    startForeground(NOTIFICATION, notification)
                }
                foreground = true
                holdWakeLock()
            }
        } catch (e: RuntimeException) {
            // ForegroundServiceStartNotAllowedException, above all: the app is
            // off screen. The download runs on, as long as Android lets us.
            Log.w(TAG, "could not keep downloading in the background", e)
        }
        return foreground
    }

    private fun leaveForeground() {
        placeholder = false
        hidePending = false
        if (!foreground) return
        try {
            stopForeground(STOP_FOREGROUND_REMOVE)
        } catch (e: RuntimeException) {
            Log.w(TAG, "could not leave the foreground", e)
        }
        foreground = false
        releaseWakeLock()
    }

    private fun build(title: String, text: String, percent: Int, seeding: Boolean): Notification {
        val manager = getSystemService(NotificationManager::class.java)
        val channel = NotificationChannel(CHANNEL, "Downloads", NotificationManager.IMPORTANCE_LOW)
        channel.description = "Progress of the downloads that are running"
        manager.createNotificationChannel(channel)     // no effect once it exists
        val builder = Notification.Builder(this, CHANNEL)
            .setSmallIcon(if (seeding) android.R.drawable.stat_sys_upload else android.R.drawable.stat_sys_download)
            .setContentTitle(title.ifEmpty { "Downloading" })
            .setContentText(text)
            .setCategory(Notification.CATEGORY_PROGRESS)
            .setOngoing(true)
            .setOnlyAlertOnce(true)
            .setShowWhen(false)
        if (Build.VERSION.SDK_INT >= 31) {
            builder.setForegroundServiceBehavior(Notification.FOREGROUND_SERVICE_IMMEDIATE)
        }
        val open = packageManager.getLaunchIntentForPackage(packageName)
        if (open != null) {
            builder.setContentIntent(
                PendingIntent.getActivity(
                    this, 0, open, PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
                ),
            )
        }
        if (percent >= 0) {
            builder.setProgress(100, percent.coerceAtMost(100), false)
        } else if (percent == -1) {
            builder.setProgress(0, 0, true)
        }
        return builder.build()
    }

    private fun holdWakeLock() {
        try {
            val lock = wakeLock ?: getSystemService(PowerManager::class.java)
                .newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "grabbit:downloads")
                .also {
                    it.setReferenceCounted(false)
                    wakeLock = it
                }
            // No time limit: it lasts as long as the foreground does.
            if (!lock.isHeld) lock.acquire()
        } catch (e: RuntimeException) {
            Log.w(TAG, "could not hold a wake lock", e)
        }
    }

    private fun releaseWakeLock() {
        try {
            wakeLock?.let { if (it.isHeld) it.release() }
        } catch (e: RuntimeException) {
            Log.w(TAG, "could not release the wake lock", e)
        }
    }

    private fun watchNetwork() {
        try {
            val connectivity = getSystemService(ConnectivityManager::class.java)
            // What it is now; the callback says nothing when there is no network at all.
            // If it cannot be asked, assume a free one, so nothing is held back.
            val active = connectivity.activeNetwork
            val capabilities = active?.let { connectivity.getNetworkCapabilities(it) }
            online = capabilities?.hasCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET) == true
            unmetered = capabilities?.hasCapability(NetworkCapabilities.NET_CAPABILITY_NOT_METERED) == true
            connectivity.registerDefaultNetworkCallback(networkCallback, Handler(Looper.getMainLooper()))
            watching = true
        } catch (e: RuntimeException) {
            online = true
            unmetered = true
            Log.w(TAG, "could not watch the network", e)
        }
    }

    private fun network(nowOnline: Boolean, nowUnmetered: Boolean) {
        if (nowOnline == online && nowUnmetered == unmetered) return
        online = nowOnline
        unmetered = nowUnmetered
        sendNetwork()
    }

    private fun sendNetwork() {
        python?.send(JSONObject().put("net", JSONObject().put("online", online).put("unmetered", unmetered)))
    }

    private fun sendForeground() {
        python?.send(JSONObject().put("foreground", foreground))
    }

    private fun index(paths: List<String>) {
        if (paths.isEmpty()) return
        try {
            MediaScannerConnection.scanFile(applicationContext, paths.toTypedArray(), null, null)
        } catch (e: RuntimeException) {
            Log.w(TAG, "could not tell Android about the finished files", e)
        }
    }

    /** Ask it to stop, and see that it does. */
    private fun retire(child: PythonProcess) {
        child.closeInput()
        leaving = child
        Thread { child.finish(LEAVE_TIMEOUT) }.start()
    }

    override fun onTimeout(startId: Int, fgsType: Int) {
        // Not expected for this type, but if Android says time is up it must be obeyed.
        leaveForeground()
        sendForeground()
    }

    override fun onDestroy() {
        destroyed = true
        try {
            scope.cancel()
            python?.let { retire(it) }
            python = null
            EngineBus.endpoint.value = null
            if (watching) {
                getSystemService(ConnectivityManager::class.java).unregisterNetworkCallback(networkCallback)
                watching = false
            }
            leaveForeground()
        } catch (e: RuntimeException) {
            Log.w(TAG, "could not shut down cleanly", e)
        }
        releaseWakeLock()
        super.onDestroy()
    }

    companion object {
        /** Sent as a download is asked for: into the foreground at once. */
        const val ACTION_FOREGROUND = "com.grabbit.nativeapp.FOREGROUND"
        const val EXTRA_TITLE = "title"
        const val EXTRA_BOOT = "after_boot"

        private const val CHANNEL = "downloads"
        private const val NOTIFICATION = 1
        // How long to stay in the foreground waiting for a download just asked for.
        private const val HOLD = 15_000L
        private const val FIRST_WAIT = 1_000L
        private const val LONGEST_WAIT = 60_000L
        private const val STEADY = 60_000L
        private const val FAILING = 3
        private const val GIVE_UP = 8
        private const val LEAVE_TIMEOUT = 15_000L

        // The last Python told to stop; the next one waits for it, even across services.
        @Volatile
        private var leaving: PythonProcess? = null
    }
}
