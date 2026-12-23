# LIGHTINGALE — build plan

Working name: **Lightingale** — *Location · Instant · Global · Help · Transmission · Integrated · Network · Global · Assistance · Link · Emergency*.

Source brief: `PROPOSAL Bluetooth Mesh.pdf` (Hamza Abdul Karim, BS Artificial Intelligence, National University of Technology).

## What is being built

An offline emergency messaging system for Pakistan's desert and disaster areas, built from four layers:

| Layer | Deliverable | Folder |
| --- | --- | --- |
| 1 — User | Android app: one big SOS control, GPS, battery, need code, BLE link to dongle, no INTERNET permission | `android/` |
| 2 — Dongle | ESP32-S3 + SX1262 firmware: BLE GATT server → LoRa 433 MHz transmitter, ACK handling, battery/solar telemetry | `firmware/dongle/` |
| 3 — Relay | ESP32-S3 + SX1262 firmware: LoRa receiver → internet bridge (Wi-Fi / optional uplink), ACK back over radio, store-and-forward | `firmware/relay/` |
| 4 — Bridge | FastAPI backend + SQLite + WebSocket live feed + Rescue 1122 webhook hook | `backend/` |
| Ops console | Offline-first rescue dispatch dashboard (map, queue, alert workflow, node health) | `dashboard/` |
| Shared wire format | `<50 byte` SOS frame, ACK, heartbeat, cancel — Python reference, C++ header, Kotlin encoder | `lg_protocol/`, `firmware/common/`, `android/.../protocol/` |
| Research & pilot | Link/mesh simulation, range-test results table & charts, paper draft, pilot proposal, BOM, field-test protocol | `simulation/`, `docs/` |

## Ground rules

- The protocol is the contract. Python is the reference implementation; C++ and Kotlin must reproduce `lg_protocol/vectors.json` byte-for-byte.
- No real field measurements are fabricated. Anything produced by the simulator is labelled **simulated/model output** and the field-data importer replaces it with measured values.
- No INTERNET permission in the Android app; the user layer works in Airplane Mode + Bluetooth.
- Everything runs offline on a laptop on the LAN. No cloud services are required.

## Verification checklist

1. `pytest lg_protocol` — codec unit tests + golden vectors.
2. `g++ -std=c++17 firmware/test/test_codec.cpp -o test_codec && ./test_codec` — C++ codec matches golden vectors.
3. `pytest backend/tests` — ingest, dedup, ACK, workflow, auth, heartbeat, stats, WebSocket.
4. Start backend → exercise API via `scripts/demo.py` and view dashboard in headless browser → screenshot reviewed.
5. `pytest simulation/tests` + `python simulation/run_range_tests.py` — results CSV/JSON + charts generated.
6. Docs present and consistent with code: README, architecture, protocol, BOM, field-test protocol, pilot proposal, paper draft, demo script.
