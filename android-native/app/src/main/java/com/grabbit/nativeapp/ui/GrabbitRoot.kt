package com.grabbit.nativeapp.ui

import androidx.activity.compose.PredictiveBackHandler
import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.core.FastOutSlowInEasing
import androidx.compose.animation.core.tween
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.slideInHorizontally
import androidx.compose.animation.slideOutHorizontally
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.platform.LocalFocusManager
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.grabbit.nativeapp.engine.Engine
import kotlin.coroutines.cancellation.CancellationException

/** Home, with the link page sliding in over it. */
@Composable
fun GrabbitRoot(
    engine: Engine,
    links: LinkViewModel,
    onSubmitLink: (String) -> Unit,
    onQueued: () -> Unit,
    modifier: Modifier = Modifier,
    showFilesCard: Boolean = false,
    onFilesSettings: () -> Unit = {},
    onFilesDismiss: () -> Unit = {},
    initialSelection: List<String> = emptyList(),
) {
    val home = engine.home.collectAsStateWithLifecycle()
    val read = remember(home) { { home.value } }
    val state = links.state
    val open = state != LinkState.Closed

    // A link shared in while the keyboard is up.
    val focus = LocalFocusManager.current
    LaunchedEffect(open) { if (open) focus.clearFocus() }

    Box(modifier.fillMaxSize()) {
        HomeScreen(
            home = read,
            engine = engine,
            linkText = { links.text },
            onLinkText = { links.text = it },
            onSubmitLink = onSubmitLink,
            showFilesCard = showFilesCard,
            onFilesSettings = onFilesSettings,
            onFilesDismiss = onFilesDismiss,
            initialSelection = initialSelection,
            covered = open,
        )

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
