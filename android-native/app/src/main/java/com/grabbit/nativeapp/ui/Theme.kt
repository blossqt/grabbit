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
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.Font
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.unit.dp
import com.grabbit.nativeapp.R
import com.grabbit.nativeapp.engine.State

// Hanami's colours, the same values as the Kivy app's theme.py.
private val Accent = Color(0xFFFFD1DC)
private val OnAccent = Color(0xFFA61E4D)
private val Rose = Color(0xFFC2255C)

/** The colours Material has no role for. */
@Immutable
data class HanamiColors(
    val accent: Color,
    val onAccent: Color,
    val edge: Color,
    val panelEdge: Color,
    val track: Color,
    val thumb: Color,
    val buttonRing: Color,
    val success: Color,
    val warning: Color,
    val buttonFace: Brush,
    val pinkFace: Brush,
)

private val PinkFace = Brush.verticalGradient(
    listOf(Color(0xFFFFF8FA), Color(0xFFFFE4EB), Color(0xFFFFC2D1)),
)

private val LightHanami = HanamiColors(
    accent = Accent,
    onAccent = OnAccent,
    edge = Color(0xFFEE9FB5),
    panelEdge = Color(0xFFECDFE3),
    track = Color(0xFFF1E8EA),
    thumb = Color(0xFFFFFFFF),
    buttonRing = Color(0xFFE0D9DC),
    success = Color(0xFF1C6D26),
    warning = Color(0xFFA26C00),
    buttonFace = Brush.verticalGradient(listOf(Color(0xFFFFFFFF), Color(0xFFF7F5F7))),
    pinkFace = PinkFace,
)

private val DarkHanami = HanamiColors(
    accent = Accent,
    onAccent = OnAccent,
    edge = Accent,
    panelEdge = Color(0xFF403F45),
    track = Color(0xFF1D1D22),
    thumb = Color(0xFF414147),
    buttonRing = Color(0xFF55545B),
    success = Color(0xFF8AD88D),
    warning = Color(0xFFFDBA54),
    buttonFace = Brush.verticalGradient(listOf(Color(0xFF46464C), Color(0xFF3C3C42))),
    pinkFace = PinkFace,
)

private val LightScheme = lightColorScheme(
    primary = Rose,
    onPrimary = Color.White,
    primaryContainer = Accent,
    onPrimaryContainer = OnAccent,
    inversePrimary = Accent,
    secondary = Rose,
    onSecondary = Color.White,
    secondaryContainer = Color(0xFFFFE6EC),
    onSecondaryContainer = OnAccent,
    tertiary = Color(0xFF6750A4),
    onTertiary = Color.White,
    tertiaryContainer = Color(0xFFEADDFF),
    onTertiaryContainer = Color(0xFF21005D),
    background = Color.White,
    onBackground = Color(0xFF1D1D22),
    surface = Color.White,
    onSurface = Color(0xFF1D1D22),
    surfaceVariant = Color(0xFFF1E8EA),
    onSurfaceVariant = Color(0xFF6E6E7A),
    surfaceTint = Rose,
    inverseSurface = Color(0xFF2B2A31),
    inverseOnSurface = Color(0xFFECECF1),
    error = Color(0xFFC62828),
    onError = Color.White,
    errorContainer = Color(0xFFF9DEDC),
    onErrorContainer = Color(0xFF410E0B),
    outline = Color(0xFFA9A5AB),
    outlineVariant = Color(0xFFE3DFE1),
    scrim = Color.Black,
    surfaceBright = Color.White,
    surfaceDim = Color(0xFFF1E8EA),
    surfaceContainerLowest = Color.White,
    surfaceContainerLow = Color(0xFFFFFAFB),
    surfaceContainer = Color(0xFFFFF6F8),
    surfaceContainerHigh = Color.White,
    surfaceContainerHighest = Color(0xFFF1E8EA),
)

private val DarkScheme = darkColorScheme(
    primary = Accent,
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
    background = Color(0xFF202127),
    onBackground = Color(0xFFECECF1),
    surface = Color(0xFF202127),
    onSurface = Color(0xFFECECF1),
    surfaceVariant = Color(0xFF3A3940),
    onSurfaceVariant = Color(0xFF9A9AA6),
    surfaceTint = Accent,
    inverseSurface = Color(0xFFECECF1),
    inverseOnSurface = Color(0xFF202127),
    error = Color(0xFFFF8A80),
    onError = Color(0xFF601410),
    errorContainer = Color(0xFF8C1D18),
    onErrorContainer = Color(0xFFF9DEDC),
    outline = Color(0xFF6C6B74),
    outlineVariant = Color(0xFF403F45),
    scrim = Color.Black,
    surfaceBright = Color(0xFF3A3940),
    surfaceDim = Color(0xFF202127),
    surfaceContainerLowest = Color(0xFF1B1C21),
    surfaceContainerLow = Color(0xFF26262C),
    surfaceContainer = Color(0xFF2B2A31),
    surfaceContainerHigh = Color(0xFF2F2E35),
    surfaceContainerHighest = Color(0xFF3A3940),
)

private val HanamiShapes = Shapes(
    extraSmall = RoundedCornerShape(4.dp),
    small = RoundedCornerShape(8.dp),
    medium = RoundedCornerShape(12.dp),
    large = RoundedCornerShape(16.dp),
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
