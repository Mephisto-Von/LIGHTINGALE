# LIGHTINGALE

[![CI](https://github.com/Mephisto-Von/LIGHTINGALE/actions/workflows/ci.yml/badge.svg)](https://github.com/Mephisto-Von/LIGHTINGALE/actions/workflows/ci.yml)

**L**ocation · **I**nstant · **G**lobal **H**elp · **T**ransmission · **I**ntegrated
**N**etwork · **G**lobal **A**ssistance · **L**ink · **E**mergency

An offline emergency messaging system for desert and disaster areas in Pakistan.
A phone sends a 24–49 byte SOS with its position, battery and need over
Bluetooth to a solar-powered dongle. The dongle sends it over a 433 MHz LoRa
mesh. A relay puts it on the internet for Rescue 1122 and returns an ACK over
the radio.

No cellular network, no internet on the phone, no internet at the sender.

## What is in this repository

| Path | What it is |
| --- | --- |
| `lg_protocol/` | Protocol v1 reference codec (Python), golden vectors, tests |
| `firmware/` | ESP32 + SX1262 firmware: shared C++ codec, `dongle/`, `relay/`, native host test |
| `backend/` | FastAPI relay endpoint, SQLite store, WebSocket feed, CSV export |
| `dashboard/` | Offline rescue operations console (plain HTML/CSS/JS, no build step) |
| `android/` | Kotlin + Compose SOS app (built and unit-tested in CI; see build status) |
| `simulation/` | Link, range and mesh models, charts, field-data importer |
| `scripts/demo.py` | End-to-end virtual demo and smoke test |
| `docs/` | Architecture, protocol tables, BOM, field test, pilot, paper draft |

## Download a build

The [latest release](https://github.com/Mephisto-Von/LIGHTINGALE/releases/latest)
holds ready-made packages, built by `.github/workflows/release.yml`:

| Package | Use |
| --- | --- |
| `lightingale_protocol-*.whl` / `.tar.gz` | Python protocol codec: `pip install lightingale_protocol-1.0.0-py3-none-any.whl` |
| `lightingale-sos-*-debug.apk` | Android SOS app (debug key, test use only) |
| `lightingale-dongle-*.bin` / `.elf` | Dongle firmware for Heltec WiFi LoRa 32 V3 |
| `lightingale-relay-*.bin` / `.elf` | Relay firmware for the same board |

See `CHANGELOG.md` for what changed in each version.

## Quickstart (dashboard + backend)

```bash
python -m pip install -r backend/requirements.txt
python backend/run.py                 # http://127.0.0.1:8000
```

Open the console, press **Simulate SOS** to try a scenario, or **Load demo** to
fill the console with sample traffic. Both are labelled *simulated*.

## Tests and checks

```bash
python -m pytest backend/tests lg_protocol simulation/tests -q   # 89 tests
g++ -std=c++17 -Wall -Wextra -Werror -Ifirmware/common \
    firmware/test/test_codec.cpp -o build/test_codec.exe && ./build/test_codec.exe
python scripts/demo.py --spawn --port 8015                       # end-to-end demo
python simulation/run_range_tests.py                             # range model + charts
python simulation/mesh_sim.py                                    # mesh model + chart
```

## Status: what is verified and what is not

Continuous checks run on every push in `.github/workflows/ci.yml` (GitHub Actions):

| Part | Verified? | Notes |
| --- | --- | --- |
| Python protocol codec | Yes | 29 tests (98% line coverage), byte-exact golden vectors |
| C++ protocol codec | Yes | Native host test with `g++`, all checks pass |
| Backend API | Yes | 34 tests (incl. webhook notifier + env config), plus live demo run |
| Dashboard | Yes | Browser-checked: desktop and 390×844 phone width, live WebSocket, no console errors |
| Simulation and charts | Yes | Model output only, clearly labelled |
| Android app | **Built in CI** | Kotlin compile, 11 unit tests (incl. golden vectors) pass, debug APK assembled and uploaded as a workflow artifact; not yet installed on a physical phone |
| Firmware (dongle, relay) | **Built in CI** | Both PlatformIO images compile and are uploaded as workflow artifacts (`.bin`/`.elf`); not yet flashed or tested on a real Heltec V3 / SX1262 board |

No field data exists yet. Every delivery, RSSI, SNR and latency number in
`simulation/results/` and `docs/figures/` comes from the model
(`data_kind: simulated-model`). Import real measurements with
`simulation/ingest_field_data.py`; it writes separate `field_results.*` files and
never overwrites the model output.

## Environment variables (backend)

| Variable | Default | Meaning |
| --- | --- | --- |
| `LIGHTINGALE_DB` / `LIGHTINGALE_DATA_DIR` | `backend/data/lightingale.db` | SQLite file or its folder |
| `LIGHTINGALE_RELAY_TOKEN` | `lightingale-dev-token` | Shared secret for relay posts |
| `LIGHTINGALE_PSK` | empty (off) | When set, SOS frames must carry a valid MIC |
| `LIGHTINGALE_ENABLE_DEMO` | `1` | `0` hides simulate/seed routes (404) |
| `LIGHTINGALE_RESCUE_WEBHOOK_URL` | empty | POST new alerts to another service |
| `LIGHTINGALE_RELAY_POSITIONS` | empty | JSON map of relay id to `{lat, lon}` |
| `LIGHTINGALE_HOST` / `LIGHTINGALE_PORT` | `127.0.0.1` / `8000` | Bind address |

## Documentation

- `docs/architecture.md` — components, data flow, failure behaviour
- `docs/protocol.md` — every byte of protocol v1
- `docs/bom.md` — bill of materials and indicative costs
- `docs/field-test-protocol.md` — how to run the range tests and record data
- `docs/pilot-proposal.md` — Quetta–Taftan pilot outline
- `docs/research-paper.md` — paper draft with simulated results only
- `docs/demo-script.md` — demo video shot list
- `docs/meshtastic-quickstart.md` — compare against Meshtastic with two nodes

## Licence and credit

Released under the Boost Software License 1.0 — see `LICENSE`.
Proposal and design brief: Hamza Abdul Karim, BS AI, National University of
Technology. Code in this repository is written for that proposal.
