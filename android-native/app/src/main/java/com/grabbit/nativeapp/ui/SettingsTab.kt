package com.grabbit.nativeapp.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.selection.selectableGroup
import androidx.compose.foundation.selection.toggleable
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.Switch
import androidx.compose.material3.SwitchDefaults
import androidx.compose.material3.Text
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.MutableState
import androidx.compose.runtime.derivedStateOf
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.em
import androidx.compose.ui.unit.sp
import androidx.lifecycle.ViewModel
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewModelScope
import androidx.lifecycle.viewmodel.compose.viewModel
import com.grabbit.nativeapp.engine.Engine
import com.grabbit.nativeapp.engine.EngineException
import com.grabbit.nativeapp.engine.Option
import com.grabbit.nativeapp.engine.Preference
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock

/**
 * The downloader's settings, kept while the tab is away. A change shows at once; they are sent one
 * after another, so that a quick second one is not undone by the answer to the first.
 */
class SettingsModel : ViewModel() {
    private class Change(val key: String, val value: String)

    private var confirmed: List<Preference>? = null     // what the downloader last said
    private val pending = ArrayList<Change>()           // tapped, not yet answered
    private val turn = Mutex()

    /** What to draw; null until the first answer. */
    var shown by mutableStateOf<List<Preference>?>(null)
        private set

    /** Why there is nothing to draw. */
    var loadError by mutableStateOf("")
        private set

    /** The setting that would not change, and why. */
    var failed by mutableStateOf("" to "")
        private set

    /** Asked again when the tab is made and after a new download, as the link page changes some. */
    suspend fun load(engine: Engine) {
        loadError = ""
        turn.withLock {
            try {
                confirmed = engine.settings()
                publish()
            } catch (e: EngineException) {
                loadError = e.message.orEmpty()
            }
        }
    }

    fun change(engine: Engine, key: String, value: String) {
        if (shown?.firstOrNull { it.key == key }?.value == value) return
        val change = Change(key, value)
        pending.add(change)
        failed = "" to ""
        publish()
        viewModelScope.launch {
            turn.withLock {
                try {
                    confirmed = engine.set(key, value)
                } catch (e: EngineException) {
                    failed = key to "That did not change. ${e.message.orEmpty()}".trim()
                } finally {
                    pending.remove(change)
                    publish()
                }
            }
        }
    }

    private fun publish() {
        shown = confirmed?.map { preference ->
            val wanted = pending.lastOrNull { it.key == preference.key }
            if (wanted == null) preference else preference.copy(value = wanted.value)
        }
    }
}

private const val LOOK = "look"

private val Looks = listOf(Option("system", "Follow the phone"), Option("light", "Light"), Option("dark", "Dark"))

/**
 * look is "system", "light" or "dark". current: the pager has settled here, and only then is the
 * downloader asked. choosing holds the key of the setting whose choices are up, or "".
 */
@Composable
fun SettingsTab(
    engine: Engine,
    padding: PaddingValues,
    look: String,
    onLook: (String) -> Unit,
    needsFileAccess: Boolean,
    onFileAccess: () -> Unit,
    current: Boolean,
    choosing: MutableState<String>,
    modifier: Modifier = Modifier,
) {
    val model = viewModel { SettingsModel() }
    var attempt by remember { mutableIntStateOf(0) }
    val home = engine.home.collectAsStateWithLifecycle()
    // Derived, so that a tick of progress composes nothing here.
    val newest by remember(home) { derivedStateOf { home.value.downloads.firstOrNull()?.id } }
    LaunchedEffect(engine, attempt, newest, current) { if (current) model.load(engine) }

    var open by choosing
    val lookPreference = remember(look) { Preference(LOOK, "Look", "Light or dark", "", Looks, look) }
    val preferences = model.shown

    Column(
        modifier
            .fillMaxSize()
            .verticalScroll(rememberScrollState())
            .padding(padding)
            .padding(bottom = 16.dp),
    ) {
        Text(
            "Settings",
            Modifier.padding(start = 24.dp, end = 24.dp, top = 40.dp, bottom = 4.dp).semantics { heading() },
            fontSize = 26.sp,
            lineHeight = 1.25.em,
            fontWeight = FontWeight.SemiBold,
            letterSpacing = (-0.02).em,
        )

        var compiled by remember { mutableStateOf<Boolean?>(null) }
        LaunchedEffect(current) { if (current) compiled = Smoothness.compiled() }
        if (compiled == false) Group("Speed") { SpeedUp() }

        Group("Look") {
            ChoiceRow(lookPreference) { open = LOOK }
        }

        if (needsFileAccess) {
            Group("Files") {
                Column(
                    Modifier.padding(horizontal = 18.dp, vertical = 12.dp),
                    verticalArrangement = Arrangement.spacedBy(12.dp),
                ) {
                    Text(
                        "Without file access, downloads are saved in the app's own folder, " +
                            "which the Downloads app does not show.",
                        fontSize = 15.sp,
                        lineHeight = 1.4.em,
                    )
                    SoftButton("Open settings", onFileAccess)
                }
            }
        }

        if (preferences == null) {
            Waiting(model.loadError) { attempt++ }
        } else {
            preferences.groupBy { it.group }.forEach { (group, members) ->
                Group(group) {
                    members.forEach { preference ->
                        if (preference.options.isEmpty()) {
                            SwitchRow(preference) { on -> model.change(engine, preference.key, on.toString()) }
                        } else {
                            ChoiceRow(preference) { open = preference.key }
                        }
                        val (key, why) = model.failed
                        if (key == preference.key) {
                            Text(
                                why,
                                Modifier
                                    .padding(start = 18.dp, end = 18.dp, bottom = 8.dp)
                                    .semantics { liveRegion = LiveRegionMode.Polite },
                                color = MaterialTheme.colorScheme.error,
                                fontSize = 13.sp,
                            )
                        }
                        // Under "Downloads at once", as in the Kivy app.
                        if (preference.key == "android_downloads_at_once") FolderRow(engine)
                    }
                }
            }
        }

        Group("About") { TrialUpdates() }
    }

    val asked = if (open == LOOK) lookPreference else preferences?.firstOrNull { it.key == open }
    if (asked != null) {
        Choices(
            asked,
            onChoose = { value ->
                if (asked.key == LOOK) onLook(value) else model.change(engine, asked.key, value)
            },
            onClose = { open = "" },
        )
    }
}

/** A heading and the pane under it. */
@Composable
private fun Group(title: String, content: @Composable ColumnScope.() -> Unit) {
    GroupTitle(title, Modifier.padding(start = 24.dp, end = 24.dp, top = 24.dp, bottom = 11.dp))
    Column(
        Modifier
            .fillMaxWidth()
            .padding(horizontal = 12.dp)
            .clip(MaterialTheme.shapes.large)
            .background(LocalHanami.current.panel)
            .padding(vertical = 4.dp),
        content = content,
    )
}

/** Still asking, or could not. */
@Composable
private fun Waiting(error: String, onRetry: () -> Unit) {
    Column(
        Modifier.fillMaxWidth().padding(horizontal = 24.dp, vertical = 24.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
        horizontalAlignment = Alignment.CenterHorizontally,
    ) {
        Text(
            error.ifEmpty { "Getting the download settings…" },
            Modifier.semantics { liveRegion = LiveRegionMode.Polite },
            color = MaterialTheme.colorScheme.onSurfaceVariant,
            fontSize = 14.sp,
            textAlign = TextAlign.Center,
        )
        if (error.isNotEmpty()) SoftButton("Try again", onRetry)
    }
}

/** A title and the line under it. */
@Composable
private fun Words(preference: Preference, modifier: Modifier = Modifier) {
    Column(modifier) {
        Text(preference.title, fontSize = 15.sp, lineHeight = 1.35.em)
        if (preference.note.isNotEmpty()) {
            Text(
                preference.note,
                Modifier.padding(top = 2.dp),
                color = MaterialTheme.colorScheme.onSurfaceVariant,
                fontSize = 13.sp,
                lineHeight = 1.35.em,
            )
        }
    }
}

// Every row is at least this, for a finger.
private val Line = Modifier.fillMaxWidth().heightIn(min = 52.dp)

@Composable
private fun SwitchRow(preference: Preference, onChange: (Boolean) -> Unit) {
    val on = preference.value == "true"
    val scheme = MaterialTheme.colorScheme
    Row(
        Modifier
            .testTag("pref:${preference.key}")
            .then(Line)
            .toggleable(value = on, role = Role.Switch, onValueChange = onChange)
            .padding(horizontal = 18.dp, vertical = 8.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(16.dp),
    ) {
        Words(preference, Modifier.weight(1f))
        // The row is the control; the switch only shows how it stands.
        Switch(
            checked = on,
            onCheckedChange = null,
            colors = SwitchDefaults.colors(
                checkedThumbColor = scheme.onPrimary,
                checkedTrackColor = scheme.primary,
                checkedBorderColor = Color.Transparent,
                uncheckedThumbColor = scheme.onSurfaceVariant,
                uncheckedTrackColor = LocalHanami.current.soft,
                uncheckedBorderColor = Color.Transparent,
            ),
        )
    }
}

@Composable
private fun ChoiceRow(preference: Preference, onClick: () -> Unit) {
    val chosen = preference.options.firstOrNull { it.key == preference.value }?.label ?: preference.value
    val dim = MaterialTheme.colorScheme.onSurfaceVariant
    // With large text there is no room side by side: the choice goes under the title.
    val stacked = LocalDensity.current.fontScale >= 1.3f
    Row(
        Modifier
            .testTag("pref:${preference.key}")
            .then(Line)
            .clickable(role = Role.Button, onClick = onClick)
            .padding(horizontal = 18.dp, vertical = 8.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        if (stacked) {
            Column(Modifier.weight(1f)) {
                Words(preference)
                Text(chosen, Modifier.padding(top = 4.dp), color = dim, fontSize = 15.sp)
            }
        } else {
            Words(preference, Modifier.weight(1f))
            Text(chosen, Modifier.widthIn(max = 160.dp), color = dim, fontSize = 15.sp, textAlign = TextAlign.End)
        }
        Icon(Icons.Forward, contentDescription = null, Modifier.size(17.dp), tint = dim)
    }
}

/** The choices for one setting, from the bottom of the screen. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun Choices(preference: Preference, onChoose: (String) -> Unit, onClose: () -> Unit) {
    val sheet = rememberModalBottomSheetState(skipPartiallyExpanded = true)
    val scope = rememberCoroutineScope()
    ModalBottomSheet(
        onDismissRequest = onClose,
        sheetState = sheet,
        containerColor = LocalHanami.current.panel,
    ) {
        Column(
            Modifier
                .verticalScroll(rememberScrollState())
                .selectableGroup()
                .padding(bottom = 16.dp),
        ) {
            Text(
                preference.title,
                Modifier.padding(horizontal = 24.dp, vertical = 8.dp).semantics { heading() },
                style = MaterialTheme.typography.titleMedium,
                fontWeight = FontWeight.SemiBold,
            )
            preference.options.forEach { option ->
                val chosen = option.key == preference.value
                Row(
                    Modifier
                        .testTag("option:${option.key}")
                        .then(Line)
                        .selectable(selected = chosen, role = Role.RadioButton) {
                            onChoose(option.key)
                            // Slides away first; taking it down at once would blink.
                            scope.launch { sheet.hide() }.invokeOnCompletion { onClose() }
                        }
                        .padding(horizontal = 24.dp, vertical = 8.dp),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(16.dp),
                ) {
                    Text(option.label, Modifier.weight(1f), fontSize = 15.sp)
                    if (chosen) {
                        Icon(
                            Icons.Check,
                            contentDescription = null,
                            Modifier.size(20.dp),
                            tint = MaterialTheme.colorScheme.primary,
                        )
                    }
                }
            }
        }
    }
}
