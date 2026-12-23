package com.grabbit.nativeapp.ui

import com.grabbit.nativeapp.engine.Download
import com.grabbit.nativeapp.engine.State
import java.time.Instant
import java.time.LocalDate
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.time.format.TextStyle
import java.util.Locale
import kotlin.math.roundToLong

// The same words for sizes, speeds and time left as app/grabbit/util.py, so phone and PC agree.
private val Units = arrayOf("B", "KiB", "MiB", "GiB", "TiB", "PiB")

fun humanSize(bytes: Long): String {
    if (bytes < 0) return ""
    var value = bytes.toDouble()
    var unit = 0
    while (value >= 1024 && unit < Units.lastIndex) {
        value /= 1024
        unit++
    }
    if (unit == 0) return "${value.toLong()} B"
    return String.format(Locale.US, if (value < 10) "%.2f %s" else "%.1f %s", value, Units[unit])
}

fun humanSpeed(bytesPerSecond: Long): String =
    if (bytesPerSecond == 0L) "" else humanSize(bytesPerSecond) + "/s"

fun humanEta(seconds: Long): String {
    if (seconds < 0 || seconds > 100 * 86_400L) return "∞"
    val days = seconds / 86_400
    val hours = seconds % 86_400 / 3_600
    val minutes = seconds % 3_600 / 60
    val secs = seconds % 60
    return when {
        days > 0 -> "${days}d ${hours}h"
        hours > 0 -> "${hours}h ${minutes}m"
        minutes > 0 -> "${minutes}m ${secs}s"
        else -> "${secs}s"
    }
}

fun humanDuration(seconds: Double): String {
    val total = seconds.roundToLong()
    if (total <= 0) return ""
    val hours = total / 3_600
    val minutes = total % 3_600 / 60
    val secs = total % 60
    return if (hours > 0) String.format(Locale.US, "%d:%02d:%02d", hours, minutes, secs)
    else String.format(Locale.US, "%d:%02d", minutes, secs)
}

/** The one line under a download's bar, as rows.py's detail_line writes it. */
fun detailLine(download: Download): String {
    val gap = "   ·   "
    if (download.state == State.ERROR) {
        return listOf("Failed", download.error).filter { it.isNotEmpty() }.joinToString(gap)
    }
    val bits = mutableListOf(download.status)
    if (download.total > 0) {
        bits += "${humanSize(download.done)} / ${humanSize(download.total)}"
    } else if (download.done > 0) {
        bits += humanSize(download.done)
    }
    if (download.downSpeed > 0) bits += "↓ ${humanSpeed(download.downSpeed)}"
    if (download.upSpeed > 0) bits += "↑ ${humanSpeed(download.upSpeed)}"
    if (download.eta > 0) bits += humanEta(download.eta)
    if (download.isTorrent && download.connections > 0) {
        val peers = maxOf(0, download.connections - download.seeds)
        bits += "${download.seeds} seed(s), $peers peer(s)"
    }
    return bits.filter { it.isNotEmpty() }.joinToString(gap)
}

private val DayAndMonth = DateTimeFormatter.ofPattern("d MMMM", Locale.UK)
private val WithYear = DateTimeFormatter.ofPattern("d MMMM yyyy", Locale.UK)

/** The date on the phone when something was added. */
fun dayOf(addedAt: Double, zone: ZoneId): LocalDate =
    Instant.ofEpochSecond(addedAt.toLong()).atZone(zone).toLocalDate()

/** "Today", "Yesterday", a day's name within the week, then "3 December" or "3 December 2025". */
fun dayLabel(day: LocalDate, today: LocalDate): String = when {
    !day.isBefore(today) -> "Today"
    day == today.minusDays(1) -> "Yesterday"
    day.isAfter(today.minusDays(7)) -> day.dayOfWeek.getDisplayName(TextStyle.FULL, Locale.UK)
    day.year == today.year -> day.format(DayAndMonth)
    else -> day.format(WithYear)
}

/** What is left to say beside a moving bar: "62% · 8.40 MiB/s · 40s left". */
fun shortLine(download: Download): String {
    if (download.state == State.ERROR) return download.error.ifEmpty { "Failed" }
    val percent = "${(download.progress * 100).toInt()}%"
    val bits = when (download.state) {
        State.DOWNLOADING -> listOf(
            if (download.total > 0) percent else humanSize(download.done),
            humanSpeed(download.downSpeed),
            if (download.eta > 0) "${humanEta(download.eta)} left" else "",
        )
        State.PAUSED -> listOf(
            "Paused",
            if (download.total > 0) "$percent of ${humanSize(download.total)}" else "",
        )
        else -> listOf(download.status, if (download.progress > 0f) percent else "")
    }
    return bits.filter { it.isNotEmpty() }.joinToString(" · ")
}
