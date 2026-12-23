package com.grabbit.nativeapp.ui

import androidx.compose.runtime.Stable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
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
class ChoiceState(val link: ReadLink) {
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

/** Holds the link page (and the link field) across rotation and other configuration changes. */
class LinkViewModel : ViewModel() {
    var text by mutableStateOf("")
    var state by mutableStateOf<LinkState>(LinkState.Closed)
        private set

    private var engine: Engine? = null
    private var reading: Job? = null

    fun open(engine: Engine, url: String) {
        close()
        this.engine = engine
        state = LinkState.Reading(url)
        reading = viewModelScope.launch {
            state = try {
                LinkState.Read(url, ChoiceState(engine.read(url)))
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
        state = LinkState.Closed
    }

    /** True when something was queued. */
    fun download(choice: Choice): Boolean {
        val now = state as? LinkState.Read ?: return false
        engine?.download(now.choices.link, choice) ?: return false
        if (now.url in text) text = ""
        state = LinkState.Closed
        return true
    }

    override fun onCleared() = close()
}
