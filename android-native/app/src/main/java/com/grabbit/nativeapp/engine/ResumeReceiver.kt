package com.grabbit.nativeapp.engine

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.util.Log
import org.json.JSONObject
import java.io.File
import kotlin.concurrent.thread

/** Consult the downloader's persisted queue, never the potentially stale screen cache. */
internal fun interruptedDownloads(queue: String): Int {
    val tasks = JSONObject(queue).optJSONArray("tasks") ?: return 0
    val active = setOf("queued", "metadata", "extracting", "downloading", "processing", "checking", "seeding")
    return (0 until tasks.length()).count { tasks.optJSONObject(it)?.optString("state") in active }
}

class ResumeReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        if (intent.action != Intent.ACTION_BOOT_COMPLETED) return
        val result = goAsync()
        thread(name = "grabbit-resume") {
            try {
                val queue = File(context.filesDir, "grabbit/tasks.json")
                if (!queue.isFile) return@thread
                val count = interruptedDownloads(queue.readText())
                if (count == 0) return@thread
                // EngineService verifies the Python installation before launching it.
                context.startForegroundService(Intent(context, EngineService::class.java).apply {
                    action = EngineService.ACTION_FOREGROUND
                    putExtra(EngineService.EXTRA_BOOT, true)
                    putExtra(EngineService.EXTRA_TITLE,
                        if (count == 1) "Resuming a download" else "Resuming $count downloads")
                })
            } catch (failure: Exception) {
                // A restricted phone may require the user to open the app first.
                Log.w("Grabbit", "Could not resume downloads at startup", failure)
            } finally {
                result.finish()
            }
        }
    }
}
