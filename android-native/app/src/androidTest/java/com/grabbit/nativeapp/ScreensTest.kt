package com.grabbit.nativeapp

import androidx.compose.ui.semantics.SemanticsActions
import androidx.compose.ui.test.assertIsNotEnabled
import androidx.compose.ui.test.hasAnyAncestor
import androidx.compose.ui.test.hasContentDescription
import androidx.compose.ui.test.hasTestTag
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.longClick
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performScrollTo
import androidx.compose.ui.test.performSemanticsAction
import androidx.compose.ui.test.performTouchInput
import androidx.compose.ui.text.TextLayoutResult
import androidx.test.ext.junit.runners.AndroidJUnit4
import com.grabbit.nativeapp.engine.Choice
import com.grabbit.nativeapp.engine.Download
import com.grabbit.nativeapp.engine.Engine
import com.grabbit.nativeapp.engine.Home
import com.grabbit.nativeapp.engine.Kind
import com.grabbit.nativeapp.engine.Link
import com.grabbit.nativeapp.engine.Option
import com.grabbit.nativeapp.engine.Piece
import com.grabbit.nativeapp.engine.ReadLink
import com.grabbit.nativeapp.engine.State
import com.grabbit.nativeapp.ui.ChoiceState
import com.grabbit.nativeapp.ui.HanamiTheme
import com.grabbit.nativeapp.ui.HomeScreen
import com.grabbit.nativeapp.ui.LinkScreen
import com.grabbit.nativeapp.ui.LinkState
import kotlinx.coroutines.flow.MutableStateFlow
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith

@RunWith(AndroidJUnit4::class)
class ScreensTest {
    @get:Rule
    val screen = createComposeRule()

    private val engine = RecordingEngine(
        listOf(
            download("paused", State.PAUSED),
            download("busy", State.DOWNLOADING),
            download("done", State.COMPLETED),
        ),
    )

    private fun showHome(engine: RecordingEngine = this.engine) = screen.setContent {
        HanamiTheme {
            HomeScreen(
                home = { engine.home.value },
                engine = engine,
                linkText = { "" },
                onLinkText = {},
                onSubmitLink = {},
            )
        }
    }

    private fun card(id: String) = screen.onNodeWithTag("card:$id")

    private fun removeButton(id: String) =
        screen.onNode(hasContentDescription("Remove") and hasAnyAncestor(hasTestTag("card:$id")))

    @Test
    fun tappingAPausedRowResumesIt() {
        showHome()
        card("paused").performClick()
        screen.runOnIdle { assertEquals(listOf(listOf("paused")), engine.resumed) }
    }

    @Test
    fun tappingAFinishedRowOpensIt() {
        showHome()
        card("done").performClick()
        screen.runOnIdle { assertEquals(listOf("done"), engine.opened) }
    }

    @Test
    fun filtersFilter() {
        showHome()
        screen.onNodeWithTag("status:paused").performScrollTo().performClick()
        card("paused").assertExists()
        card("busy").assertDoesNotExist()
        card("done").assertDoesNotExist()
    }

    @Test
    fun longPressSelects() {
        showHome()
        card("paused").performTouchInput { longClick() }
        screen.onNodeWithText("1 selected").assertExists()
        card("busy").performClick()
        screen.onNodeWithText("2 selected").assertExists()
        screen.runOnIdle { assertEquals(emptyList<List<String>>(), engine.resumed) }
    }

    @Test
    fun removingCanDeleteTheFile() {
        showHome()
        removeButton("done").performClick()
        screen.onNodeWithText("Delete it too").performClick()
        screen.runOnIdle { assertEquals(listOf(listOf("done") to true), engine.removed) }
    }

    @Test
    fun removingCanKeepTheFile() {
        showHome()
        removeButton("done").performClick()
        screen.onNodeWithText("Keep the file").performClick()
        screen.runOnIdle { assertEquals(listOf(listOf("done") to false), engine.removed) }
    }

    @Test
    fun aFailureIsShownOverSeveralLines() {
        val why = "The site said no. ".repeat(12)
        showHome(RecordingEngine(listOf(download("broken", State.ERROR).copy(error = why))))
        val layout = mutableListOf<TextLayoutResult>()
        screen.onNodeWithText("Failed", substring = true, useUnmergedTree = true)
            .performSemanticsAction(SemanticsActions.GetTextLayoutResult) { it(layout) }
        screen.runOnIdle { assertTrue(layout.single().lineCount > 1) }
    }

    @Test
    fun nothingIsCalledEmptyWhileStarting() {
        val starting = RecordingEngine(emptyList())
        starting.home.value = Home(link = Link.STARTING)
        showHome(starting)
        screen.onNodeWithText("Nothing to download yet").assertDoesNotExist()
        screen.runOnIdle { starting.home.value = Home(link = Link.READY) }
        screen.onNodeWithText("Nothing to download yet").assertExists()
    }

    @Test
    fun linkPagePassesTheChoicePicked() {
        val chosen = mutableListOf<Choice>()
        showLink(video, chosen)
        screen.onNodeWithText("Quality").assertExists()
        screen.onNodeWithText("720p").performScrollTo().performClick()
        screen.onNodeWithText("MKV").performScrollTo().performClick()
        screen.onNodeWithTag("confirm").performClick()
        screen.runOnIdle {
            assertEquals(listOf(Choice("video", "720", "mkv", "audio_mp3")), chosen)
        }
    }

    @Test
    fun untickedPiecesAreLeftOut() {
        val chosen = mutableListOf<Choice>()
        showLink(post, chosen)
        screen.onNodeWithTag("piece:1").performClick()
        screen.onNodeWithTag("confirm").performClick()
        screen.runOnIdle { assertEquals(listOf(Choice(pieces = listOf(0, 2))), chosen) }
    }

    @Test
    fun nothingTickedCannotBeDownloaded() {
        showLink(post, mutableListOf())
        screen.onNodeWithText("Deselect").performClick()
        screen.onNodeWithTag("confirm").assertIsNotEnabled()
    }

    private fun showLink(link: ReadLink, chosen: MutableList<Choice>) {
        val state = LinkState.Read(link.url, ChoiceState(link))
        screen.setContent {
            HanamiTheme {
                LinkScreen(state = state, onClose = {}, onRetry = {}, onDownload = { chosen += it })
            }
        }
    }
}

private val plain = ReadLink(
    id = "1", url = "https://example.com/a", title = "A sample", about = "Example site",
    failed = false, canSaveAsFile = false, picture = null, types = emptyList(), type = "",
    qualities = emptyList(), quality = "", containers = emptyList(), container = "",
    audio = emptyList(), audioChoice = "", audioNotes = emptyMap(), gifNote = "",
    pieces = emptyList(),
)

private val video = plain.copy(
    types = listOf(Option("video", "Video"), Option("audio", "Audio")),
    type = "video",
    qualities = listOf(Option("best", "Best"), Option("720", "720p")),
    quality = "best",
    containers = listOf(Option("mp4", "MP4"), Option("mkv", "MKV")),
    container = "mp4",
    audio = listOf(Option("audio_mp3", "MP3")),
    audioChoice = "audio_mp3",
)

private val post = plain.copy(pieces = List(3) { Piece(it, Kind.PHOTO, null, 0.0) })

private fun download(id: String, state: State) = Download(
    id = id, name = "File $id", kind = Kind.FILE, state = state, status = state.wire,
    progress = if (state == State.COMPLETED) 1f else 0.5f, done = 50, total = 100,
    downSpeed = 0, upSpeed = 0, eta = 0, seeds = 0, connections = 0,
    finished = state == State.COMPLETED, error = "", thumbnail = "", addedAt = 0.0,
)

/** Remembers what the screens asked for, and changes nothing. */
private class RecordingEngine(downloads: List<Download>) : Engine {
    override val home = MutableStateFlow(Home(downloads = downloads, link = Link.READY))
    val resumed = mutableListOf<List<String>>()
    val removed = mutableListOf<Pair<List<String>, Boolean>>()
    val opened = mutableListOf<String>()

    override suspend fun read(url: String): ReadLink = plain
    override fun download(link: ReadLink, choice: Choice) = Unit
    override fun forget(link: ReadLink) = Unit
    override fun pause(ids: Collection<String>) = Unit
    override fun resume(ids: Collection<String>) {
        resumed += ids.toList()
    }
    override fun remove(ids: Collection<String>, deleteFiles: Boolean) {
        removed += ids.toList() to deleteFiles
    }
    override fun open(id: String) {
        opened += id
    }
    override fun share(ids: Collection<String>) = Unit
    override fun dismissMessage(number: Long) = Unit
}
