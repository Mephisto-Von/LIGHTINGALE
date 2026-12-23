# Changelog

All notable changes to LIGHTINGALE. Format: [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).
Versions follow semantic versioning; protocol version is separate (`PROTOCOL_VERSION = 1`).

## [1.0.0] - 2026-12-23

### Added
- Protocol v1 binary codec in Python (`lg_protocol`) and C++ (`firmware/common`):
  SOS (24–49 B), ACK (18 B), HEARTBEAT (16 B), CANCEL (8 B), optional MIC.
- Golden vectors (`lg_protocol/vectors.json`) shared by Python, C++ and Kotlin tests.
- Dongle and relay firmware for Heltec WiFi LoRa 32 V3 (ESP32-S3 + SX1262, RadioLib).
- FastAPI relay backend: relay ingest with token auth, dedupe, ACK return, SQLite
  store, WebSocket feed, CSV export, optional rescue webhook.
- Offline rescue operations console (plain HTML/CSS/JS): alert queue, map, triage desk.
- Android SOS app (Kotlin + Compose): hold-to-send SOS, GPS, battery, need;
  no `INTERNET` permission.
- Simulation: link model, range tests, mesh model, charts, field-data importer.
- Docs: architecture, protocol tables, BOM, field test protocol, pilot proposal,
  research paper draft, demo script, Meshtastic comparison.
- CI: tests, demo, Android APK build, both firmware builds.
- Release workflow that attaches the Python wheel/sdist, APK and firmware images
  to a GitHub Release.

### Notes
- All simulated numbers are model output, not field measurements.
- The Android APK and the firmware images are not yet tested on real hardware.

[1.0.0]: https://github.com/Mephisto-Von/LIGHTINGALE/releases/tag/v1.0.0
