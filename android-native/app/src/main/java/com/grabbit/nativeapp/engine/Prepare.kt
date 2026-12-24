package com.grabbit.nativeapp.engine

import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.pm.PackageInstaller
import android.net.Uri
import android.os.Build
import android.provider.Settings
import android.util.Log
import androidx.core.content.IntentCompat
import java.io.ByteArrayOutputStream
import java.io.File
import java.util.zip.ZipEntry
import java.util.zip.ZipOutputStream
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

/**
 * An app put on by hand is compiled only once the phone lies idle on its charger, and scrolls
 * roughly till then. A shop puts the profile (what to compile) beside the app, and Android compiles
 * it as it installs. This does the same: the app, as it is on the phone, installed over itself with
 * its profile. Nothing is downloaded, and nothing of the app's own is lost.
 */
internal object Prepare {
    private const val TAG = "GrabbitPrepare"

    /** Android's page for letting this app install, or null where it already may. */
    fun permission(context: Context): Intent? =
        if (context.packageManager.canRequestPackageInstalls()) null
        else Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES, Uri.parse("package:${context.packageName}"))

    /** What ProfileInstaller left for Android, in the form this Android reads. Empty until a few seconds after opening. */
    private fun profile(context: Context): File {
        val user = android.os.Process.myUid() / 100_000
        return File("/data/misc/profiles/cur/$user/${context.packageName}/primary.prof")
    }

    /** The session last handed over: answers about any other are old ones. */
    @Volatile var current = -1
        private set

    /** Told how that session ended, when it was not installed. */
    @Volatile var ended: ((status: Int) -> Unit)? = null

    /** Hands the app, as it is, to Android, which asks. False where that cannot be done. */
    suspend fun start(context: Context): Boolean = withContext(Dispatchers.IO) {
        val bytes = try {
            profile(context).readBytes()
        } catch (e: Exception) {
            Log.w(TAG, "no profile", e)
            return@withContext false
        }
        if (bytes.isEmpty()) return@withContext false
        val dm = ByteArrayOutputStream()
        ZipOutputStream(dm).use { zip ->
            zip.putNextEntry(ZipEntry("primary.prof"))
            zip.write(bytes)
            zip.closeEntry()
        }
        ended = null
        // Without the profile there would be nothing to do this for.
        install(context, File(context.applicationInfo.sourceDir), dm.toByteArray(), orWithout = false)
    }

    /**
     * Hands an APK of this app to Android, with what to compile beside it where there is that.
     * With [orWithout], a profile Android will not take is left out and the APK goes alone.
     */
    suspend fun install(context: Context, apk: File, dm: ByteArray?, orWithout: Boolean = true): Boolean =
        withContext(Dispatchers.IO) {
            val installer = context.packageManager.packageInstaller
            var number = -1
            try {
                // One left waiting for an answer is of no more use.
                current = -1
                installer.mySessions.forEach { runCatching { installer.abandonSession(it.sessionId) } }
                val params = PackageInstaller.SessionParams(PackageInstaller.SessionParams.MODE_FULL_INSTALL)
                params.setAppPackageName(context.packageName)
                number = installer.createSession(params)
                installer.openSession(number).use { session ->
                    session.openWrite("base.apk", 0, apk.length()).use { out ->
                        apk.inputStream().use { it.copyTo(out, 1 shl 20) }
                        session.fsync(out)
                    }
                    if (dm != null) {
                        session.openWrite("base.dm", 0, dm.size.toLong()).use { out ->
                            out.write(dm)
                            session.fsync(out)
                        }
                    }
                    val told = Intent(context, PrepareReceiver::class.java)
                    if (dm != null && orWithout) told.putExtra(PrepareReceiver.PLAIN, apk.absolutePath)
                    val answer = PendingIntent.getBroadcast(
                        context, 7, told,
                        PendingIntent.FLAG_UPDATE_CURRENT or
                            if (Build.VERSION.SDK_INT >= 31) PendingIntent.FLAG_MUTABLE else 0,
                    )
                    current = number
                    session.commit(answer.intentSender)
                }
                true
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                Log.w(TAG, "could not hand the app over", e)
                if (number >= 0) runCatching { installer.abandonSession(number) }
                if (dm != null && orWithout) install(context, apk, null) else false
            }
        }
}

/** Android's answers: first that the person has to be asked. */
class PrepareReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        val status = intent.getIntExtra(PackageInstaller.EXTRA_STATUS, PackageInstaller.STATUS_FAILURE)
        if (status == PackageInstaller.STATUS_PENDING_USER_ACTION) {
            val ask = IntentCompat.getParcelableExtra(intent, Intent.EXTRA_INTENT, Intent::class.java) ?: return
            try {
                context.startActivity(ask.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
            } catch (e: RuntimeException) {
                Log.w("GrabbitPrepare", "could not ask", e)
            }
        } else if (status != PackageInstaller.STATUS_SUCCESS) {
            Log.w("GrabbitPrepare", "not installed: $status ${intent.getStringExtra(PackageInstaller.EXTRA_STATUS_MESSAGE)}")
            if (intent.getIntExtra(PackageInstaller.EXTRA_SESSION_ID, -1) != Prepare.current) return
            val apk = intent.getStringExtra(PLAIN)
            // Aborted is the person saying no, which asking again would not respect.
            if (apk == null || status == PackageInstaller.STATUS_FAILURE_ABORTED) {
                Prepare.ended?.invoke(status)
                return
            }
            val waiting = goAsync()
            val app = context.applicationContext
            CoroutineScope(Dispatchers.IO).launch {
                try {
                    if (!Prepare.install(app, File(apk), null)) Prepare.ended?.invoke(status)
                } finally {
                    waiting.finish()
                }
            }
        }
    }

    companion object {
        /** The APK to hand over once more, without its profile, should this try fail. */
        const val PLAIN = "plain"
    }
}
