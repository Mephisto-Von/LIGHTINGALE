# LIGHTINGALE protocol v1

A small binary protocol. **All multi-byte fields are little-endian.** The same
encoder exists three times and must agree byte for byte:

- `lg_protocol/codec.py` (Python, reference)
- `firmware/common/lightingale_protocol.h` (C++17, for both firmware images)
- `android/app/src/main/java/org/lightingale/sos/PayloadCodec.kt` (Kotlin)

`lg_protocol/vectors.json` holds the golden frames that all three are tested
against.

## Header byte

```
bit    7 6 5   4 3 2 1 0
       version     type
```

`header = (version << 5) | type`. Version is 1. Valid types:

| Type | Value | Frame size |
| --- | --- | --- |
| SOS | 1 | 24–49 bytes |
| ACK | 2 | 18 bytes |
| HEARTBEAT | 3 | 16 bytes |
| CANCEL | 4 | 8 bytes |

An unknown version or type is dropped, never guessed.

## SOS frame

The frame that matters. 24 fixed bytes, then 0–21 bytes of UTF-8 text, then an
optional 4-byte MIC. Maximum 49 bytes, inside the proposal's 50-byte budget.

| Offset | Size | Field | Notes |
| ---: | ---: | --- | --- |
| 0 | 1 | `header` | `(1<<5) \| 1` = `0x21` |
| 1 | 1 | `ttl` | Hops left; relay decrements |
| 2 | 2 | `msg_id` | uint16, unique per message on a device |
| 4 | 3 | `device_id` | First 3 bytes of SHA-256 of a seed string |
| 7 | 1 | `need_flags` | See below |
| 8 | 1 | `battery` | Percent 0–100; 255 = unknown |
| 9 | 4 | `timestamp` | Unix seconds, uint32 (wraps in 2106) |
| 13 | 4 | `latitude` | int32, degrees × 10⁷ |
| 17 | 4 | `longitude` | int32, degrees × 10⁷ |
| 21 | 2 | `accuracy` | Metres, uint16; 65535 = unknown |
| 23 | 1 | `text_len` | 0–21, bytes of UTF-8 text |
| 24 | N | `text` | UTF-8, N = `text_len` |
| 24+N | 0 or 4 | `mic` | Present only when bit 6 of `need_flags` is set |

### need_flags

```
bit 7     : reserved, must be 0
bit 6     : MIC present
bits 5..3 : people count, 0 = unknown, 7 = 7 or more
bits 2..0 : need code
```

### Need codes and triage priority

| Code | Need | Priority |
| ---: | --- | --- |
| 0 | Other help | medium |
| 1 | Medical | critical |
| 2 | Water | high |
| 3 | Food | high |
| 4 | Vehicle breakdown | medium |
| 5 | Fire | critical |
| 6 | Stranded / lost | high |
| 7 | Safety threat | critical |

The console sorts by priority, so medical, fire and safety alerts sit on top.

### Message authentication (optional)

When a pre-shared key is configured (`LIGHTINGALE_PSK`), the frame ends with a
4-byte MIC:

```
mic = HMAC-SHA256(key = psk bytes, message = frame[0 : 24+text_len])[0:4]
```

Bit 6 of `need_flags` is set when the MIC is present. A frame that claims a MIC
but fails the check is rejected. The MIC is 32 bits, so it stops accidental
corruption and casual spoofing — not a determined attacker. Real deployments
should rotate keys and treat the radio link as public.

## ACK frame (18 bytes)

Sent by the relay (or a forwarding node) back toward the dongle.

| Offset | Size | Field | Notes |
| ---: | ---: | --- | --- |
| 0 | 1 | `header` | `0x22` |
| 1 | 1 | `ttl` | Usually 1 |
| 2 | 2 | `msg_id` | Echo of the SOS |
| 4 | 3 | `device_id` | Echo of the SOS |
| 7 | 3 | `relay_id` | Who answered |
| 10 | 1 | `status` | 0 received, 1 forwarded, 2 delivered, 3 rejected |
| 11 | 1 | `hop_count` | Hops so far |
| 12 | 1 | `rssi` | int8, dBm at the relay |
| 13 | 1 | `snr` | int8, dB at the relay |
| 14 | 4 | `timestamp` | Unix seconds, uint32 |

Status values:

| Value | Meaning | What the phone shows |
| ---: | --- | --- |
| 0 | Received by relay | "Received by relay" |
| 1 | Forwarded by relay | "Forwarded by relay" (relay has no internet yet) |
| 2 | Delivered to Rescue 1122 | "Delivered to Rescue 1122" |
| 3 | Rejected | Malformed, unauthenticated or refused |

## HEARTBEAT frame (16 bytes)

Relay and dongle health, so the console can show which nodes are alive.

| Offset | Size | Field |
| ---: | ---: | --- |
| 0 | 1 | `header` = `0x23` |
| 1 | 1 | `ttl` |
| 2 | 3 | `node_id` |
| 5 | 1 | `battery_pct` (255 = unknown) |
| 6 | 2 | `battery_mv` |
| 8 | 2 | `solar_mv` |
| 10 | 1 | `queue_len` (frames waiting for internet) |
| 11 | 1 | `internet_up` (0 or 1) |
| 12 | 4 | `timestamp` |

## CANCEL frame (8 bytes)

Withdraws an earlier SOS, so rescuers do not drive to a false alarm.

| Offset | Size | Field |
| ---: | ---: | --- |
| 0 | 1 | `header` = `0x24` |
| 1 | 1 | `ttl` |
| 2 | 2 | `msg_id` |
| 4 | 3 | `device_id` |
| 7 | 1 | `reason` (0 false alarm, 1 no longer needed, 2 resolved) |

## LoRa profile

Shared by the dongle, the relays and the simulator.

| Setting | Value |
| --- | --- |
| Frequency | 433.0 MHz |
| Bandwidth | 125 kHz |
| Spreading factor | SF9 |
| Coding rate | 4/5 |
| Sync word | 0x12 (private network, not LoRaWAN) |
| TX power | 20 dBm |
| Preamble | 8 symbols |
| CRC | On |
| Header | Explicit |

Time on air at SF9 / 125 kHz: **0.329 s** for a 49-byte SOS, **0.185 s** for an
18-byte ACK. That slow air rate is the price of long range and link margin.

## BLE transport

The phone talks to the dongle through one GATT service.

| Item | UUID | Direction |
| --- | --- | --- |
| Service | `6c696768-7469-6e67-616c-650000000001` | — |
| RX characteristic | `...0002` | Phone writes whole frames |
| TX characteristic | `...0003` | Dongle notifies ACK frames |
| STATUS characteristic | `...0004` | Dongle notifies `LGSTAT1 ...` text |

Rules:

- MTU is raised to 83 or more; frames stay under 50 bytes so one write is enough.
- One GATT write at a time: the client queues writes and waits for the callback.
- Frames start with a version nibble, status text starts with `LGSTAT1`.

Status line format:

```
LGSTAT1 fw=1.0.0 bat=64 mv=3710 sol=0 q=2 tx=5 ack=4 rssi=-112 snr=-7 err=0
```

`err`: 0 ok, 1 radio init failed, 2 invalid phone frame, 3 transmit queue full.

## Device identity

```
device_id = SHA-256("lightingale-id:" + seed)[0:3]
```

The phone uses `android:<ANDROID_ID>` as its seed, the relay uses its configured
`LG_RELAY_ID`, and the demo uses `lightingale-demo-phone` which gives `a45801`.

Three bytes is a small space (16.7 million), so collisions are possible in a
whole-country deployment. Message deduplication therefore uses the triple
`device_id + msg_id + timestamp`, not the device id alone.

## Golden vectors

Reproduce all of them with `python -m lg_protocol.generate_vectors`.

| Name | Bytes | Frame |
| --- | ---: | --- |
| `sos_medical` | 36 | `21053412a1b2c3115700b955691871d10e788eef270c000c6e65656420696e73756c696e` |
| `sos_water_minimal` | 24 | `210501000102030aff800a576930811b1080902029ffff00` |
| `sos_urdu_mic` | 36 | `2105efbed00d017e09005c5869f81cba1200a02526230008d9bed8a7d986db8c19df8bb6` |
| `sos_max_mic` | 49 | `2105ffffffffff7f64ffffffff00175bca00d2496bfeff15313233343536373839303132333435363738393031e27bccd2` |
| `ack_received` | 18 | `22013412a1b2c3c0ffee0001940705b95569` |
| `ack_delivered` | 18 | `22013412a1b2c3c0ffee020288f80bb95569` |
| `heartbeat` | 16 | `2301c0ffee4e500f0014000100b95569` |
| `cancel` | 8 | `24053412a1b2c300` |

## Deliberate limits

- No encryption on the air. Anyone with a radio and the sync word can read
  frames. The MIC only proves the frame was not changed.
- Coordinates are truncated to about 1 cm by the ×10⁷ scale; the real limit is
  the GPS accuracy field.
- Text is capped at 21 UTF-8 bytes: about 21 Latin characters, 7 Urdu
  characters.
- A CANCEL wins over an unacknowledged SOS, but not over one already delivered;
  the console keeps both in the timeline.
