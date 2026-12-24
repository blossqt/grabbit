package com.grabbit.nativeapp.ui

import androidx.activity.compose.BackHandler
import androidx.activity.compose.PredictiveBackHandler
import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.core.FastOutSlowInEasing
import androidx.compose.animation.core.tween
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.slideInHorizontally
import androidx.compose.animation.slideInVertically
import androidx.compose.animation.slideOutHorizontally
import androidx.compose.animation.slideOutVertically
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.WindowInsetsSides
import androidx.compose.foundation.layout.asPaddingValues
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.navigationBars
import androidx.compose.foundation.layout.only
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawing
import androidx.compose.foundation.layout.statusBars
import androidx.compose.foundation.layout.windowInsetsPadding
import androidx.compose.foundation.pager.HorizontalPager
import androidx.compose.foundation.pager.rememberPagerState
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.SnackbarDuration
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.material3.Surface
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.derivedStateOf
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.platform.LocalFocusManager
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.grabbit.nativeapp.engine.Engine
import com.grabbit.nativeapp.engine.Updates
import com.grabbit.nativeapp.engine.release
import kotlin.coroutines.cancellation.CancellationException
import kotlinx.coroutines.launch

/** What the phone's settings have to say, and what to do about it. */
class Phone(
    val look: String = "system",
    val onLook: (String) -> Unit = {},
    /** Downloads cannot be put where other apps see them. */
    val needsFileAccess: Boolean = false,
    /** ...and the card on the home page about it has not been waved away. */
    val showFilesCard: Boolean = false,
    val onFileAccess: () -> Unit = {},
    val onFilesDismiss: () -> Unit = {},
)

/** The four tabs, with the link page sliding in over them. */
@Composable
fun GrabbitRoot(
    engine: Engine,
    links: LinkViewModel,
    onSubmitLink: (String) -> Unit,
    onQueued: () -> Unit,
    modifier: Modifier = Modifier,
    phone: Phone = Phone(),
    initialTab: Int = HOME,
    initialSelection: List<String> = emptyList(),
) {
    val home = engine.home.collectAsStateWithLifecycle()
    val read = remember(home) { { home.value } }
    val shelf = rememberShelf(read, engine, initialSelection)
    val state = links.state
    val open = state != LinkState.Closed

    // A link shared in while the keyboard is up.
    val focus = LocalFocusManager.current
    LaunchedEffect(open) { if (open) focus.clearFocus() }

    Surface(modifier.fillMaxSize(), color = MaterialTheme.colorScheme.surface) {
        Tabs(shelf, links, onSubmitLink, phone, covered = open, initialTab = initialTab)

        // What the page showed last, so that it does not go blank while it slides away.
        val last = remember { arrayOf<LinkState>(LinkState.Closed) }
        if (open) last[0] = state

        var back by remember { mutableFloatStateOf(0f) }
        LaunchedEffect(open) { if (open) back = 0f }
        AnimatedVisibility(
            visible = open,
            enter = slideInHorizontally(tween(280, easing = FastOutSlowInEasing)) { it } + fadeIn(tween(120)),
            exit = slideOutHorizontally(tween(220, easing = FastOutSlowInEasing)) { it } + fadeOut(tween(220)),
        ) {
            // Android's predictive back: the page follows the finger before it leaves.
            PredictiveBackHandler(enabled = open) { swipe ->
                try {
                    swipe.collect { back = it.progress }
                    links.close()
                } catch (cancelled: CancellationException) {
                    back = 0f
                    throw cancelled
                }
            }
            LinkScreen(
                state = last[0],
                onClose = links::close,
                onRetry = links::retry,
                onDownload = { if (links.download(it)) onQueued() },
                modifier = Modifier.graphicsLayer {
                    val scale = 1f - 0.08f * back
                    scaleX = scale
                    scaleY = scale
                    translationX = size.width * 0.06f * back
                },
            )
        }
    }
}

@Composable
private fun Tabs(
    shelf: Shelf,
    links: LinkViewModel,
    onSubmitLink: (String) -> Unit,
    phone: Phone,
    covered: Boolean,
    initialTab: Int,
) {
    val pager = rememberPagerState(initialPage = initialTab) { TAB_COUNT }
    val scope = rememberCoroutineScope()
    val focus = LocalFocusManager.current
    var adding by rememberSaveable { mutableStateOf(false) }
    // The setting whose choices are up, or "". Here, so that the link page can close it.
    val choosing = rememberSaveable { mutableStateOf("") }

    // A link shared in from another app: nothing may stay up over its page.
    LaunchedEffect(covered) {
        if (!covered) return@LaunchedEffect
        adding = false
        choosing.value = ""
        shelf.sheet.value = ""
        shelf.details.value = ""
        shelf.renaming.value = ""
        shelf.removing.value = ArrayList()
    }

    fun go(tab: Int) {
        focus.clearFocus()
        scope.launch {
            // Next door slides; further away would drag the tabs between across the screen.
            if (kotlin.math.abs(pager.currentPage - tab) == 1) pager.animateScrollToPage(tab)
            else pager.scrollToPage(tab)
        }
    }

    // What is ticked on one tab may not be on the next: a button must never act out of sight.
    var settled by rememberSaveable { mutableStateOf(initialTab) }
    LaunchedEffect(pager.settledPage) {
        if (pager.settledPage != settled) shelf.select(emptyList())
        settled = pager.settledPage
        if (pager.settledPage != SEARCH) focus.clearFocus()
    }
    BackHandler(enabled = pager.currentPage != HOME) { go(HOME) }
    BackHandler(enabled = shelf.selecting) { shelf.select(emptyList()) }

    val snackbar = remember { SnackbarHostState() }
    Messages(shelf, snackbar, covered)

    var updateDismissed by rememberSaveable { mutableStateOf(false) }
    val update by Updates.state.collectAsState()
    val newer = !updateDismissed && update.release != null

    val top = WindowInsets.statusBars.asPaddingValues().calculateTopPadding()
    val below = WindowInsets.navigationBars.asPaddingValues().calculateBottomPadding()
    val padding = PaddingValues(top = top, bottom = below + TabBarHeight + 16.dp)
    val hidden by rememberUpdatedState(covered || adding)
    val homeMoves = remember(pager) { { !hidden && pager.settledPage == HOME } }
    val busyMoves = remember(pager) { { !hidden && pager.settledPage == DOWNLOADING } }

    Box(Modifier.fillMaxSize().windowInsetsPadding(WindowInsets.safeDrawing.only(WindowInsetsSides.Horizontal))) {
        HorizontalPager(
            state = pager,
            modifier = Modifier.fillMaxSize(),
            // The tabs next door are made before they slide in. What they must not do
            // until they are settled on (ask, animate) they are told below.
            beyondViewportPageCount = 1,
            userScrollEnabled = !shelf.selecting,
        ) { page ->
            // A preloaded tab may contain the same actions as the visible one.
            // Keep its controls out of the accessibility tree until it is current.
            val semantics = if (page == pager.currentPage) Modifier else Modifier.clearAndSetSemantics {}
            Box(semantics.fillMaxSize()) {
                when (page) {
                    HOME -> HomeTab(
                        shelf = shelf,
                        padding = padding,
                        moving = homeMoves,
                        onShowDownloading = { go(DOWNLOADING) },
                        notice = when {
                            phone.showFilesCard -> {
                                { FilesCard(phone.onFileAccess, phone.onFilesDismiss) }
                            }
                            newer -> {
                                { UpdateCard(onDismiss = { updateDismissed = true }) }
                            }
                            else -> null
                        },
                    )
                    SEARCH -> SearchTab(shelf, padding)
                    DOWNLOADING -> DownloadingTab(shelf, padding, busyMoves)
                    else -> SettingsTab(
                        engine = shelf.engine,
                        padding = padding,
                        look = phone.look,
                        onLook = phone.onLook,
                        needsFileAccess = phone.needsFileAccess,
                        onFileAccess = phone.onFileAccess,
                        current = pager.settledPage == SETTINGS,
                        choosing = choosing,
                    )
                }
            }
        }

        AnimatedVisibility(
            visible = shelf.selecting,
            enter = slideInVertically { -it } + fadeIn(),
            exit = slideOutVertically { -it } + fadeOut(),
        ) {
            val shown by remember(shelf, pager) {
                derivedStateOf {
                    when (pager.settledPage) {
                        HOME -> shelf.unfinished + shelf.days.flatMap { it.ids }
                        SEARCH -> shelf.found
                        else -> shelf.unfinished
                    }
                }
            }
            SelectionBar(shelf, shown)
        }

        TabBar(
            // Where a swipe is going, not where it was.
            current = { pager.targetPage },
            busy = { shelf.busy.size },
            onTab = ::go,
            onAdd = { adding = true },
            modifier = Modifier.align(Alignment.BottomCenter).background(LocalHanami.current.panel),
        )
        SnackbarHost(
            snackbar,
            Modifier.align(Alignment.BottomCenter).padding(bottom = below + TabBarHeight),
        )
    }

    if (adding) {
        AddSheet(
            text = { links.text },
            onText = { links.text = it },
            onSubmit = onSubmitLink,
            onGone = { adding = false },
        )
    }
    ItemSheet(shelf)
    RemoveQuestion(shelf)
}

/** What the downloader has to say, in a bar at the bottom. */
@Composable
private fun Messages(shelf: Shelf, snackbar: SnackbarHostState, covered: Boolean) {
    val message by remember(shelf) { derivedStateOf { shelf.now.message } }
    // Saved, so that a rotation does not say the same thing twice.
    var said by rememberSaveable { mutableStateOf("") }
    // Held while the link page covers the tabs, and so the bar.
    LaunchedEffect(message?.number, covered) {
        val current = message ?: return@LaunchedEffect
        if (covered) return@LaunchedEffect
        val key = "${current.number}:${current.text}"
        if (said != key) {
            said = key
            // The newest words replace what is showing rather than waiting behind it.
            snackbar.currentSnackbarData?.dismiss()
            snackbar.showSnackbar(
                current.text,
                duration = if (current.isError) SnackbarDuration.Long else SnackbarDuration.Short,
            )
        }
        shelf.engine.dismissMessage(current.number)
    }
}
