# LIGHTINGALE relay (gateway) firmware

ESP32-S3 + SX1262 firmware for the **LoRa → internet → Rescue 1122 bridge**
node. It receives LIGHTINGALE frames from any dongle/phone in range, forwards
them to the FastAPI backend, and answers the sender with an ACK over the same
radio so the phone knows what happened without needing internet itself.

Target board: **Heltec WiFi LoRa 32 V3** (ESP32-S3, SX1262, 0.96" OLED, Li-ion
charger, Wi-Fi). The same board works as dongle or relay — only the firmware
image differs. Power it from an 18650 cell + 5–6 V solar panel (or a power bank
during bench tests).

## Build and flash

1. Copy `include/secrets.example.h` to `include/secrets.h` and fill in:
   - `LG_WIFI_SSID` / `LG_WIFI_PASSWORD` — 2.4 GHz hotspot (camp Wi-Fi, 4G/LTE
     router or rescue-unit hotspot),
   - `LG_BACKEND_URL` — e.g. `http://192.168.1.10:8000` on a LAN, or an
     `https://` URL if the bridge is reachable over the internet,
   - `LG_RELAY_TOKEN` — must equal the backend's `LIGHTINGALE_RELAY_TOKEN`
     (default `lightingale-dev-token`),
   - `LG_RELAY_ID` — 6 hex chars, unique per relay (e.g. `b0b001`),
   - `LG_RELAY_NAME` — ASCII label shown in the dashboard network panel.
2. Build and flash with PlatformIO:

```bash
cd firmware/relay
pio run -e heltec_wifi_lora_32_V3
pio run -e heltec_wifi_lora_32_V3 -t upload
pio device monitor -b 115200
```

> **Build status:** compiled successfully in GitHub Actions CI
> (`Firmware (PlatformIO builds)` job, with `secrets.example.h` copied to
> `secrets.h`). **Not yet flashed or tested on hardware.** RadioLib 7.8.1,
> Arduino-ESP32 2.0.17 (espressif32 6.9.0) and HTTPClient APIs are exercised by
> the build; the wire codec is host-tested in `firmware/test/test_codec.cpp`.

## Behaviour

- **Radio**: 433.0 MHz, 125 kHz BW, SF9, CR 4/5, sync word `0x12`, 20 dBm,
  8-symbol preamble, 1.6 V TCXO — identical to
  `lg_protocol.constants.LORA_PROFILE`. If the radio does not initialise the
  relay keeps retrying every 3 s (display shows `LoRa: INIT ERR`).
- **SOS frame** (`type 0x01`):
  1. Validates it with the shared header decode. Invalid frames are counted
     and ignored.
  2. Immediately transmits an 18-byte ACK with status `RECEIVED_BY_RELAY (0)`
     carrying its relay id, the measured RSSI/SNR and its clock.
  3. `POST /api/v1/relay/frames` with `relay_id`, `frame` (hex, verbatim),
     `rssi`, `snr`, `hop_count: 1`.
     - `2xx` → transmits ACK `DELIVERED_TO_RESCUE (2)`.
     - `401` / `403` / `422` → transmits ACK `REJECTED (3)` (bad token or
       malformed frame; check `secrets.h`).
     - connection error / timeout / `5xx` → stores the frame in the persistent
       NVS queue (12 slots) and transmits ACK `FORWARDED (1)`; if the queue is
       full it transmits `REJECTED (3)`.
- **CANCEL frame** (`0x04`): forwarded verbatim; queued on network failure (no
  ACK is defined for CANCEL in v1).
- **HEARTBEAT frame** (`0x03`): forwarded verbatim; never queued (stale
  telemetry is dropped).
- **ACK frames** are ignored — relays never acknowledge ACKs.
- **Store-and-forward**: the NVS queue survives reboot. Every 15 s, and
  immediately when Wi-Fi reconnects, up to 2 queued frames are re-posted. When
  a queued SOS is accepted, the relay transmits ACK `DELIVERED_TO_RESCUE` if
  the item is younger than 15 minutes.
- **Own heartbeat**: `POST /api/v1/relay/heartbeat` on Wi-Fi connect and every
  `LG_HEARTBEAT_INTERVAL_S` seconds with battery %, battery mV, solar mV,
  queue length and `internet_up: true`. The dashboard marks the node offline
  after `LIGHTINGALE_ONLINE_WINDOW_SECONDS` (default 900 s).
- **Wi-Fi loss**: `WiFi.reconnect()` is retried every 10 s while frames
  arriving on LoRa are queued (not lost) up to the queue limit.
- **OLED**: Wi-Fi state/IP, queue depth, SOS/OK counters, last HTTP status and
  flush/reject counters, battery/solar, last RSSI/SNR.
- **LED**: lit while Wi-Fi is connected.

## Frames are never rewritten

A relay forwards the exact bytes it received. The optional 4-byte SOS MIC
covers header, TTL, payload and text, so a relay cannot decrement the TTL
field without invalidating the MIC; multi-hop repeaters must also forward
verbatim (and simply add to the backend's duplicate/hop accounting). TTL is
therefore advisory in v1.

## HTTPS note

For `https://` backends v1 uses `WiFiClientSecure::setInsecure()`: traffic is
encrypted but the server certificate is not verified. That is acceptable only
for a pilot on a trusted network. Before any production deployment, replace
`setInsecure()` with a pinned CA certificate (`secure.setCACert(...)`) and use
`https://` for the bridge URL.

## Hardware notes

- Heltec V3 SX1262 pins: NSS 8, SCK 9, MOSI 10, MISO 11, RST 12, BUSY 13,
  DIO1 14; OLED SDA 17 / SCL 18; Vext 36; battery ADC GPIO1 via 390k/100k
  divider (`cell = pin × 4.9`) enabled by GPIO37 (LOW on V3 / V3.1, HIGH on
  V3.2 — set `LG_VBAT_CTRL_ENABLE_HIGH` in `../common/lg_board.h` for V3.2).
- No onboard solar ADC: wire your own divider to an **ADC1** pin (ADC2 is
  unavailable while Wi-Fi is running) and set `LG_SOLAR_ADC_PIN` +
  `SOLAR_ADC_DIVIDER` in `../common/lg_board.h`. With the default `-1`,
  `solar_mv` is reported as 0.
- A relay with a 5 dBi 433 MHz antenna on a mast covers the test ranges in the
  proposal (100 m–5 km line of sight; see `docs/field-test-protocol.md` for
  the measurement procedure — no field data is claimed yet).
- On boot, any queued frames from NVS are logged: `queued frames restored
  from NVS: N`.
