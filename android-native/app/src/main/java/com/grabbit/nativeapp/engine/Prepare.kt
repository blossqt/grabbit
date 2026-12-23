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
import java.io.File
import java.util.zip.ZipEntry
import java.util.zip.ZipOutputStream
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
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

    /** Hands the app to Android, which asks. False where that cannot be done. */
    suspend fun start(context: Context): Boolean = withContext(Dispatchers.IO) {
        val installer = context.packageManager.packageInstaller
        var number = -1
        try {
            val profile = profile(context).readBytes()
            if (profile.isEmpty()) return@withContext false
            val app = File(context.applicationInfo.sourceDir)
            val params = PackageInstaller.SessionParams(PackageInstaller.SessionParams.MODE_FULL_INSTALL)
            params.setAppPackageName(context.packageName)
            number = installer.createSession(params)
            installer.openSession(number).use { session ->
                session.openWrite("base.apk", 0, app.length()).use { out ->
                    app.inputStream().use { it.copyTo(out, 1 shl 20) }
                    session.fsync(out)
                }
                session.openWrite("base.dm", 0, -1).use { out ->
                    val zip = ZipOutputStream(out)
                    zip.putNextEntry(ZipEntry("primary.prof"))
                    zip.write(profile)
                    zip.closeEntry()
                    zip.finish()
                    session.fsync(out)
                }
                val answer = PendingIntent.getBroadcast(
                    context, 7, Intent(context, PrepareReceiver::class.java),
                    PendingIntent.FLAG_UPDATE_CURRENT or
                        if (Build.VERSION.SDK_INT >= 31) PendingIntent.FLAG_MUTABLE else 0,
                )
                session.commit(answer.intentSender)
            }
            true
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            Log.w(TAG, "could not hand the app over", e)
            if (number >= 0) runCatching { installer.abandonSession(number) }
            false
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
        }
    }
}
