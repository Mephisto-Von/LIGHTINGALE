# Meshtastic quickstart and comparison

The proposal promises a prototype with two Meshtastic nodes next to the
LIGHTINGALE prototype. This page is the short plan for that comparison, so both
systems are measured the same way.

## Why compare at all

Meshtastic is a mature, general-purpose LoRa mesh for text messages. It solves
"chat over LoRa" well. LIGHTINGALE solves a narrower problem: one 49-byte
structured distress frame with a triage code, an acknowledgement path and a
rescue console. The comparison shows what the narrow design buys and costs.

## Flash two nodes

1. Get two boards with an SX1262 radio on the **433 MHz** band, ideally the same
   Heltec WiFi LoRa 32 V3 boards used for the LIGHTINGALE prototype.
2. Use the Meshtastic web flasher in a Chromium browser (USB serial), or the
   `meshtastic` Python CLI: `pip install meshtastic`, then
   `meshtastic --port COM5 --set lora.region <REGION>`.
3. Region list and radio rules change between firmware releases. Pick the option
   that matches **your** legal band and power limit, and check the current PTA
   rules for Pakistan before you transmit. Do not copy a setting from a blog.
4. Set one node as the sender and one as the receiver. Give both the same
   channel name and key so they pair.
5. Send a message and confirm it arrives. Set the phone app to "position
   enabled" if you want positions in the comparison.

Read the current Meshtastic documentation for the exact menu names, because the
firmware UI changes. This page deliberately does not list them.

## Run the same test for both systems

Use `docs/field-test-protocol.md` for both, at the same site, the same day, with
the same antenna heights:

| Measurement | LIGHTINGALE | Meshtastic |
| --- | --- | --- |
| Distances | 100 m, 500 m, 1 km, 2 km, 5 km | Same |
| Trials per point | 20 | 20 |
| Delivery success | ACK received on the phone | Message appears on the receiver |
| RSSI / SNR | Dongle status line and console | Node log or app info screen |
| Time to delivery | Press to ACK | Send to display on receiver |
| Payload content | Position + need + people + note | Text + position |
| Battery life | Measure dongle current over 24 h | Measure node current over 24 h |

Record both sets in separate CSVs. Do not merge them: the LIGHTINGALE importer
expects its own schema.

## What to report

- Delivery percentage per distance per system.
- Median and 95th percentile delivery time.
- Bytes on air per message (from each system's own logs or by calculation).
- Battery current, idle and transmitting.
- Ease of use: how many taps or menus to send a distress message.
- Anything that failed, with the log line.

## Expected trade-offs (to be confirmed by measurement)

| Point | LIGHTINGALE | Meshtastic |
| --- | --- | --- |
| Payload | Fixed 49-byte frame, triage coded | Free text, longer, needs more air time |
| Acknowledgement | Explicit ACK over radio, two stages | Message routing acknowledgements, not rescue-specific |
| Phone internet | Not used, not permitted | Not required, but the app is heavier |
| Console | Built for dispatch, offline | Chat clients, no triage workflow |
| Maturity | Prototype | Widely used and maintained |
| Mesh | Relay store-and-forward, TTL | Managed mesh routing |

LIGHTINGALE should win on time-to-dispatch and on payload size; Meshtastic will
likely win on robustness and ecosystem. Write down which is which **after** the
measurements, not before.
