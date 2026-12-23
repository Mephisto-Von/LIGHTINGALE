# LIGHTINGALE dongle firmware

ESP32-S3 + SX1262 firmware for the pocket **BLE ↔ LoRa 433 MHz bridge**. It
listens for a complete LIGHTINGALE frame from the Android SOS app over BLE,
transmits it verbatim on LoRa, and forwards relay ACKs back to the phone.

Target board: **Heltec WiFi LoRa 32 V3** (ESP32-S3, SX1262, 0.96" OLED, Li-ion
charger). Any ESP32 + SX1262 board works by editing `../common/lg_board.h`.

## Build and flash

Requires [PlatformIO Core](https://docs.platformio.org/en/latest/core/installation/).

```bash
cd firmware/dongle
pio run -e heltec_wifi_lora_32_V3          # compile
pio run -e heltec_wifi_lora_32_V3 -t upload # flash over USB-C
pio device monitor -b 115200                # serial log
```

Dependencies are pinned in `platformio.ini`: `jgromes/RadioLib@~7.8.1`
(7.8.x API with `ConfigLoRa_t`; do not bump to 8.x without updating `main.cpp`)
and `olikraus/U8g2` for the OLED.

> **Build status:** this firmware has not been compiled or flashed in the
> environment that produced the repository (no PlatformIO toolchain / board
> available). The protocol bytes and the LoRa profile are covered by host tests
> (`firmware/test/test_codec.cpp`, `lg_protocol/test_codec.py`); the RadioLib
> and BLE calls were checked against the pinned library sources, but treat
> first hardware bring-up as a bring-up task.

## What it does

- Advertises as `Lightingale-D-XXXXXX` (last 3 bytes of the eFuse MAC).
- **BLE GATT**

  | Characteristic | UUID suffix | Properties | Payload |
  | --- | --- | --- | --- |
  | Service | `...000000001` | — | `6c696768-7469-6e67-616c-650000000001` |
  | RX | `...000000002` | write, write-no-response | one full frame, 8–50 bytes (SOS or CANCEL) |
  | TX | `...000000003` | notify, read | raw 18-byte ACK frames from the relay |
  | STATUS | `...000000004` | read, notify | ASCII `LGSTAT1 ...` (below) |

  Service base UUID: `6c696768-7469-6e67-616c-650000000001`. The phone must
  negotiate MTU ≥ 53 (`requestMtu(128)`) so a 50-byte frame fits one write.
- **Radio**: 433.0 MHz, 125 kHz BW, SF9, CR 4/5, sync word `0x12`, 20 dBm,
  8-symbol preamble, CRC on, 1.6 V TCXO — identical to
  `lg_protocol.constants.LORA_PROFILE`.
- **TX behaviour**
  - `SOS`: validated with the shared codec, queued (8 slots) and transmitted.
    Retried at 6 s intervals up to 3 attempts until **any** ACK with the same
    `device_id` + `msg_id` arrives. Every ACK is forwarded to the phone, so it
    sees `RECEIVED_BY_RELAY` and the later `DELIVERED_TO_RESCUE`.
  - `CANCEL`: sent twice 1.5 s apart (no ACK is defined for CANCEL in v1).
  - Other frame types from the phone are rejected, as are malformed frames.
  - The dongle never edits a frame: the optional SOS MIC stays valid end to end.
- **RX behaviour**: only ACK frames are acted on; everything else on the air is
  ignored (the relay owns SOS/HEARTBEAT/CANCEL ingestion).
- **Battery**: cell voltage is read on GPIO1 through the on-board 390k/100k
  divider (`cell = pin × 4.9`); GPIO37 enables the divider only during the
  ~10 ms sample. State of charge is a linear 3.3–4.2 V estimate.
- **Solar**: the Heltec V3 has no solar ADC channel. Set `LG_SOLAR_ADC_PIN` in
  `../common/lg_board.h` to a free ADC1 GPIO wired to your own divider (update
  `SOLAR_ADC_DIVIDER`); by default `solar_mv` is reported as 0. If you send
  dongle telemetry, use a relay or extend the firmware — the stock dongle only
  displays battery locally.
- **OLED**: shows BLE state, LoRa state, battery/solar, queue depth, TX/ACK
  counters and the last ACK RSSI/SNR.
- **LED** (GPIO35, active low): lit while a phone is connected.

## STATUS line

```
LGSTAT1 fw=1.0.0 bat=87 mv=4020 sol=0 q=0 tx=3 ack=2 rssi=-108 snr=5 err=0
```

`err`: `0` ok, `1` radio init failed, `2` last phone frame rejected,
`3` TX queue full. Counters reset on reboot. STATUS is notified at most every
2 s while connected.

## Power notes

- Heltec V3 USB-C charges a single 18650 cell (~3.7 V, 3000–3500 mAh).
- Measured average draw of this firmware is expected to be dominated by the
  BLE radio and periodic RX window (roughly 40–80 mA idle with BLE advertising,
  higher while transmitting at 20 dBm); a 3000 mAh cell therefore gives tens of
  hours, extended by a 5–6 V / 2–5 W solar panel through the board's charge
  input. **These are design estimates, not measured data** — measure with a
  USB power meter during the field range test and record it in
  `docs/field-test-protocol.md`.
- Deep-sleep duty cycling is deliberately not enabled in v1 so the phone can
  reach the dongle at any time; it is the first optimisation for a pilot.

## Wiring / board changes

No wiring is needed on the Heltec V3: SX1262 (NSS 8, SCK 9, MOSI 10, MISO 11,
RST 12, BUSY 13, DIO1 14), OLED (SDA 17, SCL 18), Vext 36, LED 35, battery
GPIO1/GPIO37 are all on-board. For another board, edit the pin map and LoRa
profile in `../common/lg_board.h`; keep the LoRa profile identical to
`lg_protocol/constants.py` so relays and dongles interoperate.
