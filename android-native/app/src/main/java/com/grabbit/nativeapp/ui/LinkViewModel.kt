package com.grabbit.nativeapp.ui

import androidx.compose.runtime.Stable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.lifecycle.SavedStateHandle
import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.grabbit.nativeapp.engine.Choice
import com.grabbit.nativeapp.engine.Engine
import com.grabbit.nativeapp.engine.ReadLink
import kotlin.coroutines.cancellation.CancellationException
import kotlinx.coroutines.Job
import kotlinx.coroutines.launch

/** What has been chosen for one read link; kept with it so a rotation loses nothing. */
@Stable
class ChoiceState(val link: ReadLink, val engine: Engine? = null) {
    var frameAt by mutableStateOf(0.0)
    var frameFormat by mutableStateOf("png")
    var type by mutableStateOf(link.type.ifEmpty { link.types.firstOrNull()?.key.orEmpty() })
    var quality by mutableStateOf(link.quality.ifEmpty { link.qualities.firstOrNull()?.key.orEmpty() })
    var container by mutableStateOf(link.container.ifEmpty { link.containers.firstOrNull()?.key.orEmpty() })
    var audio by mutableStateOf(link.audioChoice.ifEmpty { link.audio.firstOrNull()?.key.orEmpty() })
    var ticked by mutableStateOf(link.pieces.map { it.place }.toSet())

    val canDownload get() = !link.failed && (link.pieces.size <= 1 || ticked.isNotEmpty())

    fun choice(): Choice {
        val offered = link.types.isNotEmpty()
        val some = link.pieces.size > 1 && ticked.size < link.pieces.size
        return Choice(
            type = if (offered) type else "",
            quality = if (offered) quality else "",
            container = if (offered) container else "",
            audio = if (offered) audio else "",
            pieces = if (some) ticked.sorted() else null,
            frameAt = if (type == "image") frameAt else 0.0,
            frameFormat = frameFormat,
        )
    }
}

sealed interface LinkState {
    data object Closed : LinkState
    data class Reading(val url: String) : LinkState
    data class Read(val url: String, val choices: ChoiceState) : LinkState
    /** The read itself threw; there is no link to forget. */
    data class Broken(val url: String, val error: String) : LinkState
}

private const val TYPED = "typed"
private const val OPEN = "open"

/**
 * Holds the link page (and the link field) across rotation. The typed text and the open link's
 * address are also saved, to outlive Android ending the process.
 */
class LinkViewModel(private val saved: SavedStateHandle) : ViewModel() {
    private var typed by mutableStateOf(saved.get<String>(TYPED).orEmpty())
    var text: String
        get() = typed
        set(value) {
            typed = value
            saved[TYPED] = value
        }
    var state by mutableStateOf<LinkState>(LinkState.Closed)
        private set

    private var engine: Engine? = null
    private var reading: Job? = null

    fun open(engine: Engine, url: String) = start(engine, url) { url }

    /** A link another app sent; getting it may mean copying a file first. */
    fun openShared(engine: Engine, link: suspend () -> String?) = start(engine, null, link)

    /** After the process was ended: reads the link that was open again. */
    fun restore(engine: Engine) {
        if (state != LinkState.Closed) return
        saved.get<String>(OPEN)?.let { open(engine, it) }
    }

    private fun start(engine: Engine, known: String?, link: suspend () -> String?) {
        close()
        this.engine = engine
        state = LinkState.Reading(known.orEmpty())
        reading = viewModelScope.launch {
            val url = known ?: link()
            if (url == null) {
                state = LinkState.Broken("", "That file could not be read")
                return@launch
            }
            saved[OPEN] = url
            state = LinkState.Reading(url)
            state = try {
                LinkState.Read(url, ChoiceState(engine.read(url), engine))
            } catch (cancelled: CancellationException) {
                throw cancelled
            } catch (error: Exception) {
                LinkState.Broken(url, error.message ?: "That link could not be read")
            }
        }
    }

    fun retry() {
        val url = when (val now = state) {
            is LinkState.Read -> now.url
            is LinkState.Broken -> now.url
            else -> return
        }
        open(engine ?: return, url)
    }

    /** Leaving the page: stop a read under way, and let go of one not wanted. */
    fun close() {
        reading?.cancel()
        reading = null
        (state as? LinkState.Read)?.let { engine?.forget(it.choices.link) }
        saved.remove<String>(OPEN)
        state = LinkState.Closed
    }

    /** True when something was queued. */
    fun download(choice: Choice): Boolean {
        val now = state as? LinkState.Read ?: return false
        engine?.download(now.choices.link, choice) ?: return false
        if (now.url in text) text = ""
        saved.remove<String>(OPEN)
        state = LinkState.Closed
        return true
    }

    override fun onCleared() {
        reading?.cancel()
        (state as? LinkState.Read)?.let { engine?.forget(it.choices.link) }
    }
}
