# Bill of materials

Prices are **indicative only** (December 2026, small-quantity retail). They are
a planning aid, not a quote. Get local quotes before you submit a budget.

## Dongle (one per user group)

| Part | Spec | Qty | Unit (PKR) | Notes |
| --- | --- | ---: | ---: | --- |
| MCU + radio board | Heltec WiFi LoRa 32 V3 (ESP32-S3 + SX1262, OLED) | 1 | 5,500 | 433 MHz variant; pins are fixed in `firmware/common/lg_board.h` |
| Battery | 18650 Li-ion, 3,000–3,400 mAh, protected | 1 | 900 | Protected cell only |
| Solar panel | 6 V, 2 W, polycrystalline | 1 | 1,200 | Tilt 30°, facing south |
| Charger | TP4056 with protection, USB-C | 1 | 200 | Or a CN3065 solar charger |
| Antenna | 433 MHz, 2 dBi, SMA | 1 | 350 | Never power the radio without it |
| Enclosure | IP65 plastic box, 100×68×50 mm | 1 | 600 | Drill a vent for the battery, seal the antenna |
| Misc | wire, heat shrink, SMA pigtail, standoffs | 1 | 400 | |
| **Dongle total** | | | **≈ 9,150** | |

## Relay (one per coverage area)

| Part | Spec | Qty | Unit (PKR) | Notes |
| --- | --- | ---: | ---: | --- |
| MCU + radio board | Heltec WiFi LoRa 32 V3 | 1 | 5,500 | Same board as the dongle |
| Antenna | 433 MHz, 5 dBi, 1.5 m mast | 1 | 900 | Height matters more than gain |
| Power | 5 V 2 A USB supply or 12 V→5 V converter | 1 | 800 | Site dependent |
| Backup | 12 V 7 Ah SLA or 18650 pack | 1 | 2,500 | Optional; keeps the relay alive in outages |
| Enclosure | IP65 box + pole clamps | 1 | 1,200 | |
| **Relay total** | | | **≈ 10,900** | |

A relay without backup power costs about 8,400 PKR.

## Phone side

| Part | Spec | Qty | Notes |
| --- | --- | ---: | --- |
| Android phone | Android 8.0 (API 26) or newer, BLE, GPS | 1 | Already owned by the user in most cases |
| App | `android/` debug APK | — | Free, open source, side-loadable |

## Test equipment (one set for the whole project)

| Part | Purpose | Indicative cost (PKR) |
| --- | --- | ---: |
| Two Heltec boards (dongle + relay) | Range tests, prototype demo | 11,000 |
| USB power bank | Field power for the relay during tests | 2,500 |
| Measuring tape or GPS app | Distance marking at 100 m steps | — |
| Laptop | Runs backend and dashboard | Owner's own |
| Second phone | Photographs the ACK screen during tests | Owner's own |

## Cost of a small pilot (Quetta–Taftan, 5 relay sites)

| Item | Qty | Cost (PKR) |
| --- | ---: | ---: |
| Dongles for 20 volunteer vehicles | 20 | 183,000 |
| Relays at 5 sites (with backup power) | 5 | 54,500 |
| Spare boards and antennas (15 %) | 1 lot | 35,000 |
| Travel for two field campaigns | 2 | 120,000 |
| **Pilot total** | | **≈ 392,500** |

Roughly 400,000 PKR (about 1,400 USD) for a five-site pilot with twenty dongles.
The dominant recurring cost is not hardware: it is the people who watch the
console and the fuel for rescue vehicles.

## Notes for procurement

- Buy the **433 MHz** Heltec variant, not 868/915.
- Confirm the SX1262 and the board revision: V3 and V3.2 differ in the battery
  divider enable polarity (`LG_VBAT_CTRL_ENABLE_HIGH` in `firmware/common/lg_board.h`).
- Order 10 % extra boards; ESP32 boards fail more often than radios in the field.
- Keep the three shared encoder files in step if you change the protocol:
  Python, C++ and Kotlin.
