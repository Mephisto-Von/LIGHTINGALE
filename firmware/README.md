# LIGHTINGALE firmware

Two Arduino/PlatformIO images for the **Heltec WiFi LoRa 32 V3** (ESP32-S3 +
SX1262, 433 MHz, OLED, Li-ion charger):

| Folder | Role | Needs uplink? |
| --- | --- | --- |
| `dongle/` | Pocket bridge: BLE GATT from the phone ↔ LoRa 433 MHz | No (phone has no internet) |
| `relay/` | Gateway: LoRa 433 MHz → Wi-Fi → FastAPI bridge → LoRa ACKs | Wi-Fi / 4G hotspot |
| `common/` | Shared protocol codec (`lightingale_protocol.h`) + board map (`lg_board.h`) | — |
| `test/` | Native C++17 host test for the codec (`test_codec.cpp`) | — |

Both images include the same `common/lightingale_protocol.h`, which follows
the byte layout in `docs/protocol.md` and is byte-identical to
`lg_protocol/codec.py` (golden vectors in `lg_protocol/vectors.json`).

## Host test (works without hardware)

```bash
g++ -std=c++17 -Wall -Wextra -O2 -I firmware/common firmware/test/test_codec.cpp -o build/test_codec
./build/test_codec
```

On Windows (MinGW): `build\test_codec.exe`. The test checks golden SOS / ACK /
HEARTBEAT / CANCEL vectors, MIC bit handling, and malformed-frame rejection.

## Firmware builds (PlatformIO, requires toolchain)

```bash
cd firmware/dongle && pio run -e heltec_wifi_lora_32_V3
cd ../relay && cp include/secrets.example.h include/secrets.h   # then edit
pio run -e heltec_wifi_lora_32_V3
```

Pinned dependencies: `platform = espressif32@^6.9.0` (Arduino-ESP32 2.0.x),
`jgromes/RadioLib@~7.8.1`, `olikraus/U8g2@^2.35.30`.

> **Build status:** neither image has been compiled or flashed in the
> environment that produced this repository (no PlatformIO / hardware). The
> codec is host-tested; the RadioLib 7.8.1, Arduino-ESP32 2.0.17 BLE/WiFi/
> HTTPClient calls used here were checked against the pinned library headers.
> Expect normal first-bring-up work (antenna, battery polarity, TCXO revision,
> OLED address on clone boards) when flashing real hardware.

## Board map (Heltec V3)

| Function | GPIO |
| --- | --- |
| SX1262 SCK / MISO / MOSI / NSS | 9 / 11 / 10 / 8 |
| SX1262 RST / BUSY / DIO1 | 12 / 13 / 14 |
| OLED SDA / SCL (SSD1306 0x3C) | 17 / 18 |
| Vext (3V3 rail enable, active LOW) | 36 |
| User LED (active LOW) | 35 |
| User button | 0 |
| Battery ADC (390k/100k divider, ×4.9) | 1 |
| Battery divider enable (LOW on V3/V3.1, HIGH on V3.2) | 37 |

Edit `common/lg_board.h` if your board or revision differs. If you change the
LoRa profile (`frequency`, `bandwidth`, `spreadingFactor`, `codingRate`,
`syncWord`, `power`, `preambleLength`) you must change
`lg_protocol/constants.py` too so dongles, relays and the simulator agree.

## LoRa profile

433.0 MHz · 125 kHz BW · SF9 · CR 4/5 · sync word `0x12` (private) · 20 dBm ·
8-symbol preamble · CRC on · explicit header · TCXO 1.6 V. A 49-byte SOS is
0.3287 s of airtime and an 18-byte ACK is 0.1853 s at this profile (computed by
`simulation/link_model.py`), under the 50-byte payload budget.

## Tested assumptions

- RadioLib 7.8.1 uses `ConfigLoRa_t` with `SX1262::begin(config)`;
  `SX1262` defaults `tcxoVoltage = 1.6 V` and applies it on DIO3.
- `SX1262::transmit()` is blocking and leaves the radio in standby, so every
  transmit path calls `radio.startReceive()` afterwards.
- The BLE GATT server uses Arduino-ESP32 2.0.x Bluedroid classes
  (`BLEDevice`, `BLEServer`, `BLECharacteristic`, `BLE2902`); `BLEDevice::setMTU(128)`
  lets the phone write a 50-byte SOS in a single ATT write after negotiating
  MTU. No BLE pairing is required in v1.
- Wi-Fi/BLE coexistence: the relay uses Wi-Fi only; the dongle uses BLE only
  (Wi-Fi is never started on the dongle).
