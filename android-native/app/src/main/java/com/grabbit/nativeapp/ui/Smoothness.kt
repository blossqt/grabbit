package com.grabbit.nativeapp.ui

import android.os.Build
import android.os.Handler
import android.os.HandlerThread
import android.os.Process
import android.view.FrameMetrics
import android.view.Window
import androidx.profileinstaller.ProfileVerifier
import kotlin.math.roundToInt
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext

/**
 * How smoothly the pages have moved on this phone, as Android measured it. Only frames that follow
 * one another closely count: the flowers' ten a second, and one drawn alone, say nothing of it.
 */
internal object Smoothness {
    private const val KEPT = 1200
    private const val MOVING = 50_000_000L              // nanoseconds: further apart is not moving
    private const val ENOUGH = 60

    private val apart = LongArray(KEPT)
    private val late = BooleanArray(KEPT)
    private var count = 0
    private var last = 0L

    private val handler by lazy {
        Handler(HandlerThread("frames", Process.THREAD_PRIORITY_BACKGROUND).apply { start() }.looper)
    }

    fun watch(window: Window) {
        window.addOnFrameMetricsAvailableListener({ _, metrics, _ -> note(metrics) }, handler)
    }

    @Synchronized
    private fun note(metrics: FrameMetrics) {
        val at = metrics.getMetric(FrameMetrics.INTENDED_VSYNC_TIMESTAMP)
        val since = at - last
        last = at
        if (metrics.getMetric(FrameMetrics.FIRST_DRAW_FRAME) == 1L || since !in 1..MOVING) return
        val allowed = if (Build.VERSION.SDK_INT >= 31) metrics.getMetric(FrameMetrics.DEADLINE) else 16_666_667L
        apart[count % KEPT] = since
        late[count % KEPT] = metrics.getMetric(FrameMetrics.TOTAL_DURATION) > allowed
        count++
    }

    /** "120 frames a second, 2% late", or "" before anything has moved. */
    @Synchronized
    fun words(): String {
        val held = minOf(count, KEPT)
        if (held < ENOUGH) return ""
        val usual = apart.copyOf(held).also { it.sort() }[held / 2]
        val share = 100f * late.take(held).count { it } / held
        return "${(1e9 / usual).roundToInt()} frames a second, ${share.roundToInt()}% late"
    }

    /** Whether Android has compiled the app yet; null where it cannot say. */
    suspend fun compiled(): Boolean? = withContext(Dispatchers.IO) {
        try {
            val status = ProfileVerifier.getCompilationStatusAsync().get()
            status.isCompiledWithProfile.takeIf {
                status.profileInstallResultCode !=
                    ProfileVerifier.CompilationStatus.RESULT_CODE_ERROR_UNSUPPORTED_API_VERSION
            }
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            null
        }
    }
}
