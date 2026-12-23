# LIGHTINGALE SOS app (Android)

One big hold-to-send SOS button. The app builds a 24–49 byte frame with your
position, battery and need, and sends it to a LIGHTINGALE dongle over Bluetooth
Low Energy. The dongle owns the LoRa radio; the phone never uses the internet.

**The app has no `INTERNET` permission.** It works in Airplane Mode with
Bluetooth and GPS on.

## Build status

**Built and unit-tested in GitHub Actions CI** (`.github/workflows/ci.yml`,
`Android app (unit tests + debug APK)` job):
- `./gradlew :app:testDebugUnitTest` — 11 tests pass, including the golden-vector
  parity checks against `../lg_protocol/vectors.json`.
- `./gradlew :app:assembleDebug` — debug APK assembled and uploaded as the
  `lightingale-debug-apk` workflow artifact.

The APK has not yet been installed on a physical phone or exercised against a
real dongle; radio/BLE bring-up on hardware is still to do. Build it yourself
with the steps below (same commands the CI job runs).

## Build

Requirements: JDK 17, Android SDK 35, Gradle 8.9 (the wrapper jar is included).

```bash
cd android
./gradlew :app:assembleDebug        # macOS / Linux
gradlew.bat :app:assembleDebug      # Windows
```

The APK lands in `app/build/outputs/apk/debug/app-debug.apk`.

Run the codec tests:

```bash
./gradlew :app:testDebugUnitTest
```

The test (`app/src/test/java/org/lightingale/sos/PayloadCodecTest.kt`) compares
the Kotlin codec with the golden vectors from `../lg_protocol/vectors.json` byte
for byte (the same vectors used by the Python and C++ reference codecs).

## Install and use

1. `adb install -r app/build/outputs/apk/debug/app-debug.apk`
2. Open **Lightingale** and allow location and nearby-device permissions.
3. Switch Bluetooth on. Airplane Mode may stay on.
4. Tap **Scan for dongle** and connect to `Lightingale-D-XXXX`.
5. Pick a need, set the number of people, add a short note (21 UTF-8 bytes).
6. Hold the red button for 1.5 seconds.
7. Wait for the ACK card: *Received by relay*, *Forwarded*, or *Delivered to
   Rescue 1122*.

The dongle transmits up to three LoRa attempts, six seconds apart, and stops as
soon as an ACK arrives; the app repeats the BLE handoff only if no ACK is heard
after the dongle's retry window. **Cancel SOS** sends a cancel frame with the
same message id.

## Files

| File | Purpose |
| --- | --- |
| `app/src/main/java/org/lightingale/sos/Protocol.kt` | Constants, enums, BLE UUIDs, status parser |
| `app/src/main/java/org/lightingale/sos/PayloadCodec.kt` | Frame encode/decode (SOS, ACK, heartbeat, cancel) |
| `app/src/main/java/org/lightingale/sos/BleSosClient.kt` | Scan, connect, write frames, read ACKs |
| `app/src/main/java/org/lightingale/sos/LocationProvider.kt` | GPS fix and battery level |
| `app/src/main/java/org/lightingale/sos/SosViewModel.kt` | Send, retry, ACK tracking, log |
| `app/src/main/java/org/lightingale/sos/ui/SosScreen.kt` | Compose UI |
| `app/src/main/AndroidManifest.xml` | Permissions: Bluetooth and location only |

## Permissions

| Permission | Why |
| --- | --- |
| `BLUETOOTH_SCAN`, `BLUETOOTH_CONNECT` (Android 12+) | Find and talk to the dongle |
| `BLUETOOTH`, `BLUETOOTH_ADMIN` (Android 11 and older) | Same, legacy names |
| `ACCESS_FINE_LOCATION` | GPS fix for the payload, and BLE scanning on older Android |

There is no `INTERNET` permission. If a future change adds one, treat it as a
protocol change and document it.

## Limits

- A frame is at most 49 bytes, so the note is 21 bytes at most.
- The app does not store or resend SOS frames after a restart.
- No map, no contact list: the SOS goes to the rescue console through the relay.
