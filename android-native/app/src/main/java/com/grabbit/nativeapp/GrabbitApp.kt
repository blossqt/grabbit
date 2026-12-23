package com.grabbit.nativeapp

import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.runtime.Composable
import com.grabbit.nativeapp.engine.Engine
import com.grabbit.nativeapp.ui.GrabbitRoot
import com.grabbit.nativeapp.ui.HOME
import com.grabbit.nativeapp.ui.HanamiTheme
import com.grabbit.nativeapp.ui.LinkViewModel
import com.grabbit.nativeapp.ui.Phone

/** The whole interface: Hanami's theme round the screens. dark is null to follow the phone. */
@Composable
fun GrabbitApp(
    engine: Engine,
    links: LinkViewModel,
    onSubmitLink: (String) -> Unit,
    onQueued: () -> Unit,
    dark: Boolean? = null,
    phone: Phone = Phone(),
    initialTab: Int = HOME,
    initialSelection: List<String> = emptyList(),
) {
    HanamiTheme(dark = dark ?: isSystemInDarkTheme()) {
        GrabbitRoot(
            engine = engine,
            links = links,
            onSubmitLink = onSubmitLink,
            onQueued = onQueued,
            phone = phone,
            initialTab = initialTab,
            initialSelection = initialSelection,
        )
    }
}
