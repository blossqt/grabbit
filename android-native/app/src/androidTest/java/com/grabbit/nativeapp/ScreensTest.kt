package com.grabbit.nativeapp

import androidx.compose.runtime.remember
import androidx.compose.ui.semantics.SemanticsActions
import androidx.compose.ui.test.assertIsNotEnabled
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.longClick
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performScrollTo
import androidx.compose.ui.test.performSemanticsAction
import androidx.compose.ui.test.performTextInput
import androidx.compose.ui.test.performTextReplacement
import androidx.compose.ui.test.performTouchInput
import androidx.compose.ui.text.TextLayoutResult
import androidx.lifecycle.SavedStateHandle
import androidx.test.ext.junit.runners.AndroidJUnit4
import com.grabbit.nativeapp.engine.Choice
import com.grabbit.nativeapp.engine.Download
import com.grabbit.nativeapp.engine.Engine
import com.grabbit.nativeapp.engine.Home
import com.grabbit.nativeapp.engine.Kind
import com.grabbit.nativeapp.engine.Link
import com.grabbit.nativeapp.engine.Option
import com.grabbit.nativeapp.engine.Piece
import com.grabbit.nativeapp.engine.Preference
import com.grabbit.nativeapp.engine.ReadLink
import com.grabbit.nativeapp.engine.State
import com.grabbit.nativeapp.ui.ChoiceState
import com.grabbit.nativeapp.ui.DOWNLOADING
import com.grabbit.nativeapp.ui.GrabbitRoot
import com.grabbit.nativeapp.ui.HOME
import com.grabbit.nativeapp.ui.SEARCH
import com.grabbit.nativeapp.ui.SETTINGS
import com.grabbit.nativeapp.ui.HanamiTheme
import com.grabbit.nativeapp.ui.LinkViewModel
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

    private var typed = ""

    private fun show(engine: RecordingEngine = this.engine, tab: Int = HOME) = screen.setContent {
        HanamiTheme {
            GrabbitRoot(
                engine = engine,
                links = remember { LinkViewModel(SavedStateHandle()) },
                onSubmitLink = { typed = it },
                onQueued = {},
                initialTab = tab,
            )
        }
    }

    private fun card(id: String) = screen.onNodeWithTag("card:$id")

    @Test
    fun speedGraphOpensAndCloses() {
        show(tab = DOWNLOADING)
        screen.onNodeWithTag("speed-graph").assertDoesNotExist()
        screen.onNodeWithTag("transfer-speed").performClick()
        screen.onNodeWithTag("speed-graph").assertExists()
        screen.onNodeWithTag("transfer-speed").performClick()
        screen.onNodeWithTag("speed-graph").assertDoesNotExist()
    }

    @Test
    fun tappingAPausedOneResumesIt() {
        show(tab = DOWNLOADING)
        card("paused").performClick()
        screen.runOnIdle { assertEquals(listOf(listOf("paused")), engine.resumed) }
    }

    @Test
    fun tappingAFinishedOneOpensIt() {
        show()
        card("done").performClick()
        screen.runOnIdle { assertEquals(listOf("done"), engine.opened) }
    }

    @Test
    fun theTabsLeadSomewhere() {
        show()
        screen.onNodeWithTag("tab:$DOWNLOADING").performClick()
        card("busy").assertExists()
        card("done").assertDoesNotExist()
        screen.onNodeWithTag("tab:$SETTINGS").performClick()
        screen.onNodeWithText("Follow the phone").assertExists()
        screen.onNodeWithTag("pref:wifi_only").performScrollTo().performClick()
        screen.runOnIdle { assertEquals(listOf("wifi_only" to "true"), engine.changed) }
    }

    @Test
    fun searchFinds() {
        show(tab = SEARCH)
        screen.onNodeWithTag("search").performTextInput("one")
        card("done").assertExists()
        card("busy").assertDoesNotExist()
    }

    @Test
    fun holdingOpensItsSheetAndSelects() {
        show()
        card("done").performTouchInput { longClick() }
        screen.onNodeWithTag("sheet").assertExists()
        screen.onNodeWithText("Select").performClick()
        screen.onNodeWithText("1 selected").assertExists()
        card("done").performClick()
        screen.onNodeWithText("1 selected").assertDoesNotExist()
        screen.runOnIdle { assertEquals(emptyList<String>(), engine.opened) }
    }

    private fun removeDone() {
        show()
        card("done").performTouchInput { longClick() }
        screen.onNodeWithText("Remove").performClick()
    }

    @Test
    fun removingCanDeleteTheFile() {
        removeDone()
        screen.onNodeWithText("Delete it too").performClick()
        screen.runOnIdle { assertEquals(listOf(listOf("done") to true), engine.removed) }
    }

    @Test
    fun removingCanKeepTheFile() {
        removeDone()
        screen.onNodeWithText("Keep the file").performClick()
        screen.runOnIdle { assertEquals(listOf(listOf("done") to false), engine.removed) }
    }

    @Test
    fun aFailureIsShownOverSeveralLines() {
        val why = "The site said no. ".repeat(12)
        show(RecordingEngine(listOf(download("broken", State.ERROR).copy(error = why))), DOWNLOADING)
        val layout = mutableListOf<TextLayoutResult>()
        screen.onNodeWithText("The site said no", substring = true, useUnmergedTree = true)
            .performSemanticsAction(SemanticsActions.GetTextLayoutResult) { it(layout) }
        screen.runOnIdle { assertTrue(layout.single().lineCount > 1) }
    }

    @Test
    fun nothingIsCalledEmptyWhileStarting() {
        val starting = RecordingEngine(emptyList())
        starting.home.value = Home(link = Link.STARTING)
        show(starting)
        screen.onNodeWithText("Nothing here yet").assertDoesNotExist()
        screen.runOnIdle { starting.home.value = Home(link = Link.READY) }
        screen.onNodeWithText("Nothing here yet").assertExists()
    }

    @Test
    fun aTypedLinkIsHandedOver() {
        show()
        screen.onNodeWithTag("add").performClick()
        screen.onNodeWithTag("link").performTextReplacement("https://example.com/a")
        screen.onNodeWithTag("continue").performClick()
        screen.waitUntil(5_000) { typed == "https://example.com/a" }
    }

    @Test
    fun aFrameCanBeSavedEvenWhenPreviewIsUnavailable() {
        val chosen = mutableListOf<Choice>()
        showLink(video.copy(type = "image", types = listOf(Option("image", "Frame")), duration = 65.0), chosen)
        screen.onNodeWithTag("frame-time").assertExists()
        screen.onNodeWithText("JPG").performScrollTo().performClick()
        screen.onNodeWithTag("confirm").performClick()
        screen.runOnIdle {
            assertEquals("image", chosen.single().type)
            assertEquals("jpg", chosen.single().frameFormat)
        }
    }

    @Test
    fun linkPagePassesTheChoicePicked() {
        val chosen = mutableListOf<Choice>()
        showLink(video, chosen)
        screen.onNodeWithText("Quality").assertExists()
        screen.onNodeWithTag("row:quality").performScrollTo().performClick()
        screen.onNodeWithTag("option:720").performClick()
        screen.onNodeWithTag("row:container").performScrollTo().performClick()
        screen.onNodeWithTag("option:mkv").performClick()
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
    id = id, name = if (id == "done") "File one" else "File $id", kind = Kind.FILE, state = state, status = state.wire,
    progress = if (state == State.COMPLETED) 1f else 0.5f, done = 50, total = 100,
    downSpeed = 0, upSpeed = 0, eta = 0, seeds = 0, connections = 0,
    finished = state == State.COMPLETED, error = "", thumbnail = "", addedAt = System.currentTimeMillis() / 1000.0,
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

    val changed = mutableListOf<Pair<String, String>>()
    private var wifi = "false"
    override suspend fun settings() =
        listOf(Preference("wifi_only", "Downloads", "Wi-Fi only", "", emptyList(), wifi))
    override suspend fun set(key: String, value: String): List<Preference> {
        changed += key to value
        wifi = value
        return settings()
    }
}
