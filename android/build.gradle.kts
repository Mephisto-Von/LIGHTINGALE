// LIGHTINGALE SOS — pinned, known-good toolchain (AGP 8.7.x / Gradle 8.9 / Kotlin 2.0.x).
// See README.md: the app has no INTERNET permission and talks only to the dongle over BLE.
plugins {
    id("com.android.application") version "8.7.3" apply false
    id("org.jetbrains.kotlin.android") version "2.0.21" apply false
    id("org.jetbrains.kotlin.plugin.compose") version "2.0.21" apply false
}
