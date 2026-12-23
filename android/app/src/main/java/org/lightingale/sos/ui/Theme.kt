package org.lightingale.sos.ui

import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.darkColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color

// Desert-dusk palette, the same one the rescue console uses.
val PetrolDeep = Color(0xFF081E25)
val Petrol = Color(0xFF0B2B33)
val PetrolLight = Color(0xFF123A44)
val Sand = Color(0xFFF2D8A7)
val SandDim = Color(0xFFC7B48C)
val Amber = Color(0xFFFFB020)
val Vermilion = Color(0xFFF0603C)
val Green = Color(0xFF57BE93)
val Blue = Color(0xFF63B3D9)

private val Colors = darkColorScheme(
    primary = Amber,
    onPrimary = PetrolDeep,
    secondary = Green,
    onSecondary = PetrolDeep,
    tertiary = Vermilion,
    background = PetrolDeep,
    onBackground = Sand,
    surface = Petrol,
    onSurface = Sand,
    surfaceVariant = PetrolLight,
    onSurfaceVariant = SandDim,
    error = Vermilion,
    onError = PetrolDeep,
    outline = SandDim,
)

@Composable
fun LightingaleTheme(content: @Composable () -> Unit) {
    MaterialTheme(colorScheme = Colors, content = content)
}
