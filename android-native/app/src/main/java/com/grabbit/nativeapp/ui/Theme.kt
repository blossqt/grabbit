package com.grabbit.nativeapp.ui

import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Shapes
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.Immutable
import androidx.compose.runtime.staticCompositionLocalOf
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.Font
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.unit.dp
import com.grabbit.nativeapp.R
import com.grabbit.nativeapp.engine.State

// Hanami's pinks on soft greys (the user's choice, 2026-12-23): no outlines, panes told apart by shade.
private val Accent = Color(0xFFFFD1DC)
private val OnAccent = Color(0xFFA61E4D)
private val Rose = Color(0xFFC2255C)

/** The colours Material has no role for. The page is colorScheme.surface. */
@Immutable
data class HanamiColors(
    val dark: Boolean,
    val accent: Color,
    val onAccent: Color,
    /** A pane lying on the page, and the tab bar. */
    val panel: Color,
    /** Round buttons, and where a picture will be. */
    val soft: Color,
    /** The part of a bar or ring still to come. */
    val track: Color,
    val success: Color,
    val warning: Color,
)

private val LightHanami = HanamiColors(
    dark = false,
    accent = Accent,
    onAccent = Color(0xFF8F1F48),
    panel = Color(0xFFF8F7F9),
    soft = Color(0xFFD9D7DC),
    track = Color(0x1A000000),
    success = Color(0xFF1C6D26),
    warning = Color(0xFF8A5B00),
)

private val DarkHanami = HanamiColors(
    dark = true,
    accent = Accent,
    onAccent = Color(0xFF7D1B3F),
    panel = Color(0xFF222226),
    soft = Color(0xFF34343A),
    track = Color(0x1FFFFFFF),
    success = Color(0xFF8AD88D),
    warning = Color(0xFFFDBA54),
)

private val LightScheme = lightColorScheme(
    primary = Rose,
    onPrimary = Color.White,
    primaryContainer = Accent,
    onPrimaryContainer = OnAccent,
    inversePrimary = Accent,
    secondary = Rose,
    onSecondary = Color.White,
    secondaryContainer = Color(0xFFF6D9E1),
    onSecondaryContainer = OnAccent,
    tertiary = Color(0xFF6750A4),
    onTertiary = Color.White,
    tertiaryContainer = Color(0xFFEADDFF),
    onTertiaryContainer = Color(0xFF21005D),
    background = Color(0xFFE8E7EA),
    onBackground = Color(0xFF1D1C21),
    surface = Color(0xFFE8E7EA),
    onSurface = Color(0xFF1D1C21),
    surfaceVariant = Color(0xFFD9D7DC),
    onSurfaceVariant = Color(0xFF65636D),
    surfaceTint = Rose,
    inverseSurface = Color(0xFF2B2A31),
    inverseOnSurface = Color(0xFFECECF1),
    error = Color(0xFFC62828),
    onError = Color.White,
    errorContainer = Color(0xFFF9DEDC),
    onErrorContainer = Color(0xFF410E0B),
    outline = Color(0xFFA9A5AB),
    outlineVariant = Color(0xFFD3D1D7),
    scrim = Color.Black,
    surfaceBright = Color(0xFFF8F7F9),
    surfaceDim = Color(0xFFD9D7DC),
    surfaceContainerLowest = Color(0xFFFFFFFF),
    surfaceContainerLow = Color(0xFFF8F7F9),
    surfaceContainer = Color(0xFFF8F7F9),
    surfaceContainerHigh = Color(0xFFF8F7F9),
    surfaceContainerHighest = Color(0xFFD9D7DC),
)

private val DarkScheme = darkColorScheme(
    primary = Color(0xFFFFB3C6),
    onPrimary = OnAccent,
    primaryContainer = Accent,
    onPrimaryContainer = OnAccent,
    inversePrimary = Rose,
    secondary = Accent,
    onSecondary = OnAccent,
    secondaryContainer = Color(0xFF3D2B33),
    onSecondaryContainer = Accent,
    tertiary = Color(0xFFD0BCFF),
    onTertiary = Color(0xFF381E72),
    tertiaryContainer = Color(0xFF4F378B),
    onTertiaryContainer = Color(0xFFEADDFF),
    background = Color(0xFF161619),
    onBackground = Color(0xFFF1F0F4),
    surface = Color(0xFF161619),
    onSurface = Color(0xFFF1F0F4),
    surfaceVariant = Color(0xFF34343A),
    onSurfaceVariant = Color(0xFF9F9DA8),
    surfaceTint = Accent,
    inverseSurface = Color(0xFFECECF1),
    inverseOnSurface = Color(0xFF202127),
    error = Color(0xFFFF8A80),
    onError = Color(0xFF601410),
    errorContainer = Color(0xFF8C1D18),
    onErrorContainer = Color(0xFFF9DEDC),
    outline = Color(0xFF6C6B74),
    outlineVariant = Color(0xFF34343A),
    scrim = Color.Black,
    surfaceBright = Color(0xFF34343A),
    surfaceDim = Color(0xFF161619),
    surfaceContainerLowest = Color(0xFF111113),
    surfaceContainerLow = Color(0xFF222226),
    surfaceContainer = Color(0xFF222226),
    surfaceContainerHigh = Color(0xFF26262B),
    surfaceContainerHighest = Color(0xFF34343A),
)

private val HanamiShapes = Shapes(
    extraSmall = RoundedCornerShape(8.dp),
    small = RoundedCornerShape(12.dp),
    medium = RoundedCornerShape(16.dp), // pictures
    large = RoundedCornerShape(22.dp), // panes
    extraLarge = RoundedCornerShape(28.dp),
)

/** Geist Serif is for the app's name and titles only; the rest is the phone's own font. */
val TitleFont = FontFamily(Font(R.font.geist_serif))

val LocalHanami = staticCompositionLocalOf { LightHanami }

@Composable
fun HanamiTheme(dark: Boolean = isSystemInDarkTheme(), content: @Composable () -> Unit) {
    CompositionLocalProvider(LocalHanami provides if (dark) DarkHanami else LightHanami) {
        MaterialTheme(
            colorScheme = if (dark) DarkScheme else LightScheme,
            shapes = HanamiShapes,
            content = content,
        )
    }
}

@Composable
fun stateColor(state: State): Color = when (state) {
    State.DOWNLOADING, State.EXTRACTING -> MaterialTheme.colorScheme.primary
    State.METADATA, State.PROCESSING -> MaterialTheme.colorScheme.tertiary
    State.SEEDING, State.COMPLETED -> LocalHanami.current.success
    State.PAUSED, State.QUEUED -> MaterialTheme.colorScheme.outline
    State.CHECKING -> LocalHanami.current.warning
    State.ERROR -> MaterialTheme.colorScheme.error
}
