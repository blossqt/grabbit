package com.grabbit.nativeapp.ui

import androidx.compose.runtime.Composable
import androidx.compose.runtime.Immutable
import androidx.compose.runtime.MutableState
import androidx.compose.runtime.Stable
import androidx.compose.runtime.State
import androidx.compose.runtime.derivedStateOf
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.structuralEqualityPolicy
import com.grabbit.nativeapp.engine.Download
import com.grabbit.nativeapp.engine.Engine
import com.grabbit.nativeapp.engine.Home
import com.grabbit.nativeapp.engine.Kind
import com.grabbit.nativeapp.engine.State as Doing
import java.time.LocalDate
import java.time.ZoneId

/**
 * The parts of a download that rarely change. A picture or row is composed from this, so a tick of
 * progress or speed does not compose it again.
 */
@Immutable
data class CardFace(
    val id: String,
    val name: String,
    val kind: Kind,
    val state: Doing,
    val finished: Boolean,
    val thumbnail: String,
    /** "212 MiB"; "" when not known. For finished ones only. */
    val size: String,
)

fun Download.face() =
    CardFace(id, name, kind, state, finished, thumbnail, if (finished && total > 0) humanSize(total) else "")

/** Finished downloads of one day, newest first. */
@Immutable
data class Day(val label: String, val ids: List<String>)

val Doing.idle get() = this == Doing.PAUSED || this == Doing.ERROR

/** The kinds the search page can be narrowed to: a key and its words. */
val KindFilters = listOf(
    "all" to "All", "video" to "Videos", "image" to "Photos", "file" to "Files", "torrent" to "Torrents",
)

fun matches(download: Download, words: String, kind: String): Boolean {
    val kindFits = when (kind) {
        "torrent" -> download.isTorrent
        "video" -> download.kind == Kind.VIDEO
        "image" -> download.kind == Kind.PHOTO
        "file" -> download.kind == Kind.FILE
        else -> true
    }
    return kindFits && words.split(' ').all { it.isEmpty() || download.name.contains(it, ignoreCase = true) }
}

/**
 * What every tab shares: the downloads sorted into what each shows, what is selected, and what a
 * tap or hold does. Everything here is a State or a derived one: read each where it is drawn, and
 * only that part composes again.
 */
@Stable
class Shelf(
    private val home: () -> Home,
    val engine: Engine,
    private val picked: MutableState<ArrayList<String>>,
    /** What the "remove?" question is about; empty when it is not asked. */
    val removing: MutableState<ArrayList<String>>,
    /** Whose sheet is open: held down on. "" for none. */
    val sheet: MutableState<String>,
    /** Whose details, and whose new name, are up: both go on after the sheet has gone. */
    val details: MutableState<String>,
    val renaming: MutableState<String>,
    val searchWords: MutableState<String>,
    val searchKind: MutableState<String>,
) {
    val now: Home get() = home()

    private val byId by derivedStateOf { home().downloads.associateBy { it.id } }

    /** Not whole on the phone yet: under way, waiting, paused or failed. Newest first. */
    val unfinished: List<String> by derivedStateOf(structuralEqualityPolicy()) {
        home().downloads.filter { !it.finished }.sortedByDescending { it.addedAt }.map { it.id }
    }

    /** Of those, the ones going on by themselves: the tab bar's number. */
    val busy: List<String> by derivedStateOf(structuralEqualityPolicy()) {
        unfinished.filter { byId[it]?.state?.idle == false }
    }

    /**
     * Today, and each finished one with when it was added. Cheap to make at every tick; days is
     * worked out again only when this differs.
     */
    private val whole by derivedStateOf(structuralEqualityPolicy()) {
        LocalDate.now() to home().downloads.filter { it.finished }.map { it.id to it.addedAt }
    }

    val days: List<Day> by derivedStateOf(structuralEqualityPolicy()) {
        val (today, list) = whole
        val zone = ZoneId.systemDefault()
        // One label for each date, however many were added on it.
        val labels = HashMap<LocalDate, String>()
        list.sortedByDescending { it.second }
            .groupBy { (_, addedAt) ->
                val day = dayOf(addedAt, zone)
                labels.getOrPut(day) { dayLabel(day, today) }
            }
            .map { (label, ones) -> Day(label, ones.map { it.first }) }
    }

    /** The search page's answer; everything while nothing is typed or chosen. */
    val found: List<String> by derivedStateOf(structuralEqualityPolicy()) {
        home().downloads.filter { matches(it, searchWords.value, searchKind.value) }
            .sortedByDescending { it.addedAt }.map { it.id }
    }

    /** What is selected and still in the list. */
    val selection: Set<String> by derivedStateOf(structuralEqualityPolicy()) {
        picked.value.filterTo(LinkedHashSet()) { it in byId }
    }
    val selecting: Boolean by derivedStateOf { selection.isNotEmpty() }

    /** The download as it is this moment. Reading it composes again at every tick: prefer face(). */
    fun download(id: String): Download? = byId[id]

    fun select(ids: Collection<String>) {
        picked.value = ArrayList(ids)
    }

    fun flip(id: String) = select(if (id in selection) selection - id else selection + id)

    /** A tap: tick it while selecting; open what is whole; start again what is paused or failed. */
    fun tap(id: String) {
        val download = byId[id] ?: return
        when {
            selecting -> flip(id)
            download.finished -> engine.open(id)
            download.state.idle -> engine.resume(listOf(id))
            else -> sheet.value = id
        }
    }

    /** Held down: its sheet, or a tick while selecting. */
    fun hold(id: String) {
        if (selecting) flip(id) else sheet.value = id
    }

    /** Pause, or go on. */
    fun toggle(id: String) {
        val download = byId[id] ?: return
        if (download.state.idle) engine.resume(listOf(id)) else engine.pause(listOf(id))
    }

    fun askToRemove(ids: Collection<String>) {
        removing.value = ArrayList(ids)
    }
}

@Composable
fun rememberShelf(home: () -> Home, engine: Engine, initialSelection: List<String> = emptyList()): Shelf {
    val picked = rememberSaveable { mutableStateOf(ArrayList(initialSelection)) }
    val removing = rememberSaveable { mutableStateOf(ArrayList<String>()) }
    val sheet = rememberSaveable { mutableStateOf("") }
    val details = rememberSaveable { mutableStateOf("") }
    val renaming = rememberSaveable { mutableStateOf("") }
    val words = rememberSaveable { mutableStateOf("") }
    val kind = rememberSaveable { mutableStateOf("all") }
    return remember(home, engine) { Shelf(home, engine, picked, removing, sheet, details, renaming, words, kind) }
}

/** The face of one download, kept while a removed one fades out. */
@Composable
fun Shelf.face(id: String): State<CardFace?> = remember(this, id) {
    var last: CardFace? = null
    derivedStateOf { download(id)?.face()?.also { last = it } ?: last }
}

/** Its progress, 0..1, to be read only while drawing. */
@Composable
fun Shelf.progress(id: String): () -> Float = remember(this, id) { { download(id)?.progress ?: 0f } }

/** Whether it is ticked. */
@Composable
fun Shelf.isSelected(id: String): State<Boolean> = remember(this, id) { derivedStateOf { id in selection } }
