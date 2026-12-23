# Architecture

LIGHTINGALE has five pieces. Each piece has one job, and each can fail without
stopping the ones before it.

```
        BLE 2.4 GHz          LoRa 433 MHz            Internet
 ┌───────────┐  ≤49 B   ┌───────────┐  ≤49 B  ┌───────────┐  HTTPS   ┌───────────────┐
 │ Android   │─────────▶│  Dongle   │────────▶│   Relay   │─────────▶│  Backend      │
 │ SOS app   │◀─────────│ ESP32 +   │◀────────│ ESP32 +   │◀─────────│  FastAPI      │
 └───────────┘  ACK     │ SX1262    │  ACK    │ SX1262    │ ack_frame└───────┬───────┘
   no internet          │ solar +   │  mesh   │ Wi-Fi     │                  │ WebSocket
   Airplane Mode OK     │ 18650     │ forward │ uplink    │          ┌───────▼───────┐
                        └───────────┘         └───────────┘          │   Dashboard   │
                                                                     │ rescue console│
                                                                     └───────────────┘
```

## 1. Android SOS app (`android/`)

- Builds the SOS frame: GPS fix, battery, need code, people count, a ≤21-byte
  note, optional MIC.
- Sends it to the dongle over BLE and shows the ACK that comes back.
- Has **no `INTERNET` permission**. It cannot reach the internet even by mistake.
- Retries up to 3 times, 6 s apart, until an ACK for its message arrives.

## 2. Dongle (`firmware/dongle/`)

The bridge between the phone and the radio. Carried by a person, a motorbike or
a volunteer post. Powered by 18650 + solar.

- BLE GATT server: service `6c696768-...0001`, RX write `...0002`, TX notify
  `...0003`, status `...0004`.
- On a valid phone frame, it queues the frame for LoRa transmission and keeps
  retrying until an ACK with the same message id comes back.
- When the radio hears an ACK, it notifies the phone.
- Every few seconds it publishes a `LGSTAT1 ...` status line: battery, solar,
  queue, TX count, ACK count, last RSSI and SNR.
- Ignores SOS frames overheard on the radio: it is a transmitter for its own
  phone, not a relay.

## 3. Relay (`firmware/relay/`)

The internet window. Sits on a roof, a shop or a volunteer's home with Wi-Fi.

- LoRa receiver. On an SOS it sends a **RECEIVED_BY_RELAY** ACK at once, so the
  phone knows the message is safe with someone.
- Forwards mesh frames whose TTL allows it (TTL − 1, with a duplicate cache).
- Posts the frame to the backend. On HTTP 200 it sends a
  **DELIVERED_TO_RESCUE** ACK with the relay's id, RSSI and SNR.
- On 4xx (malformed or rejected) it sends a **REJECTED** ACK.
- When the uplink is down, it keeps up to 12 frames in flash (NVS), sends a
  **FORWARDED** ACK, and flushes when the link returns.
- Sends a JSON heartbeat every 300 s and a binary heartbeat frame as well.
- Does not rewrite the frame. The original bytes reach the backend.

## 4. Backend (`backend/`)

FastAPI + SQLite. One process, no external services.

- `POST /api/v1/relay/frames` — ingest one relay frame. Needs `X-Relay-Token`
  or a Bearer token. Decodes with `lg_protocol`, verifies the MIC when a PSK is
  set, deduplicates on `device_id + msg_id + sent_timestamp`, stores the alert
  and returns `alert_id`, `created`, and an `ack_frame` hex for the relay.
- `POST /api/v1/relay/heartbeat` — relay status.
- `GET /api/v1/alerts`, `GET /api/v1/alerts/{id}`, `PATCH /api/v1/alerts/{id}` —
  queue listing, detail, and workflow updates (`status`, `note`, `assigned_to`).
- `GET /api/v1/nodes`, `GET /api/v1/stats`, `GET /api/v1/export/alerts.csv`.
- `WS /ws` — pushes `alert.created`, `alert.updated`, `node.updated`.
- `/api/v1/demo/*` — simulate, seed, clear. Off when `LIGHTINGALE_ENABLE_DEMO=0`.
- Serves the dashboard at `/`.

Alert status flow:

```
new ─▶ acknowledged ─▶ dispatched ─▶ rescued ─▶ closed
 │           │              │
 │           └──────────────┴────────────▶ false_alarm   (via CANCEL)
 └───────────────────────────────────────▶ closed / false_alarm
```

`closed` and `false_alarm` are terminal. The API returns 409 on a reopen.

## 5. Dashboard (`dashboard/`)

Vanilla HTML, CSS and JavaScript. No build step, no CDN, no external fonts or
tiles: it works on a laptop in a tent with no internet.

- Left pane: alert queue, sorted by triage priority. Tabs: Active, All, Resolved.
- Middle: an inline SVG map of Pakistan and neighbours from bundled Natural
  Earth data, with relay markers, alert markers and the planned N-40 corridor.
- Right: alert detail (timeline, notes, workflow buttons) or relay detail, plus
  the node network list.
- Live updates over WebSocket; falls back to polling every 6 s.
- "Simulate SOS" and "Load demo" are clearly marked simulated. They disappear
  when the backend disables demo mode.

## Failure behaviour

| Failure | What happens |
| --- | --- |
| Phone out of BLE range | App shows "No ACK" after 3 tries; user can retry |
| No relay in LoRa range | No ACK; SOS stays pending on the phone |
| Relay up, internet down | Relay stores the frame, sends FORWARDED; flushes later |
| Backend down | Relay keeps queuing up to 12 frames, keeps sending ACKs |
| Duplicate frame (mesh copies) | Backend deduplicates; second copy adds a relay note only |
| False alarm | Phone sends CANCEL; alert moves to `false_alarm` |
| GPS fix missing | Frame is still sent with position 0, 0 and accuracy unknown |

## Security notes

- The radio link is public. Frames are not encrypted; a 4-byte MIC can be added
  with a pre-shared key.
- The relay token is a shared secret in firmware. Treat it like a password and
  use HTTPS for the relay uplink in real deployments.
- The phone holds no credentials at all.

## Limits to be honest about

- No real field data yet. All performance numbers are from the model.
- The 433 MHz ISM band rules and PTA acceptance must be checked before a pilot.
- The LoRa air rate is slow: a busy relay can carry roughly 2–3 SOS frames per
  second at SF9, far more than a real valley generates, but not a city.
