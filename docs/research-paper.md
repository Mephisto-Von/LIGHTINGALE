# LIGHTINGALE: A Low-Cost LoRa Mesh for Offline Emergency Messages in Pakistan's Desert Corridors

**Draft.** Results in Section 6 come from a simulation model, not from field
measurements. Replace them with measured data before submission. Sections marked
`[FIELD DATA]` must be filled from `simulation/results/field_results.*`.

Author: Hamza Abdul Karim — BS Artificial Intelligence, National University of
Technology (NUTECH), Islamabad.

## Abstract

Large parts of Balochistan have no cellular coverage, so a distress call from the
N-40 desert corridor may wait hours before anyone knows it exists. We present
LIGHTINGALE, an offline emergency messaging system in which a phone sends a
24–49 byte SOS — position, battery, need code, people count and a short note —
over Bluetooth to a solar-powered dongle. The dongle transmits it over a 433 MHz
LoRa mesh to a relay that forwards it to a rescue console and returns an
acknowledgement over the radio. The phone needs no internet permission and works
in Airplane Mode. In a simulation of the link budget at SF9/125 kHz/20 dBm we
find model-estimated delivery of 100 % up to 5 km in open desert, and a fall to
15.6 % at 5 km in a stressed village environment. A 24-hour mesh simulation of a
20×20 km area shows 93.3 % delivery with one relay and 100 % with five, at a
median press-to-console latency of 1.66 s once the alert reaches a relay.
Hardware cost is about 9,000 PKR per dongle. *These are model estimates; field
measurement is planned.*

## 1. Introduction

Rescue 1122 responds well when it has a location. The failure is upstream: in
desert and disaster areas there is often no way to send the first message.
Satellite messengers cost more than a monthly income, and cellular coverage
stops at the last town.

We ask a narrower question than "how do we connect the desert": how do we get
*fifty bytes* — an identity, a position, a need — from a person with no signal to
a dispatcher with a map, at a cost a volunteer can carry?

Our contributions:

1. A compact protocol (v1) that fits position, battery, need, people count and a
   21-byte note into 49 bytes, with an optional 4-byte message authentication
   code.
2. Three independent, byte-identical implementations (Python reference, C++
   firmware, Kotlin app) checked against shared golden vectors.
3. An acknowledgement path over the same radio, so the sender learns that the
   message reached a relay and, separately, that it reached rescue.
4. An offline-first rescue console that runs on a laptop with no internet.
5. A simulation model of range and mesh delivery that the field data will
   replace.

## 2. Related work

- **LoRa / LoRaWAN** gives long range at low power but assumes gateways with
  internet backhaul. LIGHTINGALE assumes the backhaul is the unreliable part and
  treats store-and-forward as normal operation.
- **Meshtastic** builds a LoRa mesh for text chat. It is general-purpose and
  heavier per message; LIGHTINGALE optimises for one very small, structured
  emergency frame with a triage code and an acknowledgement. A comparison plan is
  in `docs/meshtastic-quickstart.md`.
- **Satellite messengers** (inReach-class devices) work anywhere with sky view
  and cost far more per unit and per month.
- **Cell broadcast and SMS** need working towers, which is exactly what a
  disaster removes.

## 3. System design

Five components: Android app, dongle (ESP32-S3 + SX1262), relay (same board with
Wi-Fi), backend (FastAPI + SQLite) and an offline dashboard. Full detail is in
`docs/architecture.md`.

Key design choices:

| Choice | Reason |
| --- | --- |
| 433 MHz | Better penetration of terrain and walls than 868/915 MHz, and a widely used ISM band |
| SF9 / 125 kHz | About 10 dB more link margin than SF7, at 0.33 s per SOS frame |
| No internet on the phone | Removes the permission that would silently route around the radio |
| Relay-less operation impossible | Deliberate: someone with internet must exist somewhere, and the ACK tells the sender whether they were reached |
| ACK over radio | The sender's only proof; a phone with no internet cannot check a server |
| Store-and-forward in relay flash | Desert uplinks fail often; the message must survive the outage |

## 4. Protocol

All fields little-endian; the SOS frame is 24 fixed bytes, then 0–21 bytes of
UTF-8 text, then an optional 4-byte MIC. Header byte: `(version << 5) | type`.
Need codes carry triage priority: medical, fire and safety are *critical*; water,
food and stranded are *high*; other and vehicle are *medium*. Every byte is
documented in `docs/protocol.md`.

Correctness is enforced by golden vectors: 8 frames, reproduced byte for byte by
the Python, C++ and Kotlin encoders. The C++ codec is tested on the host with
`g++`; the Python codec has 29 tests; the Kotlin unit tests (11, including the
golden vectors) run in GitHub Actions CI as part of the Android build.

## 5. Method: link and mesh model

Because field data was not available at the time of writing, performance is
estimated with a documented model (`simulation/link_model.py`,
`simulation/mesh_sim.py`). We state the assumptions so a reader can judge them.

**Link model.** Log-distance path loss with environment-specific exponent,
clutter loss, shadow fading per press and small fading per attempt:

```
PL(d) = PL(d0) + 10·n·log10(d/d0) + clutter + shadow + attempt
RSSI  = Pt + Gt - Lt + Gr - Lr - PL
```

with `Pt = 20 dBm`, `Gt = Gr = 2 dBi`, `Lt = Lr = 1.5 dB`. A frame decodes when
RSSI ≥ −129 dBm (SX1262 sensitivity at SF9/125 kHz/CR 4/5). Reported SNR is
`RSSI − (−117.03 dBm)` clamped to [−20, 12] dB. Three attempts, 6 s apart.
Latency is press → relay ACK: `(attempt−1)·6 s + 0.329 s + 0.15 s + 0.185 s`.

**Environments.** Open desert (n = 2.5, σ = 3.5 dB, 1 dB clutter), scrub/low
dunes (n = 2.9, σ = 5.0 dB, 4 dB), village/walls/rubble (n = 3.4, σ = 6.0 dB,
8 dB). 250 trials per distance point, seed 20260723.

**Mesh model.** 20×20 km area, 1,500 SOS events spread uniformly over 24 h,
relay placement per scenario, backhaul as an alternating renewal process (up
110 min, down 14 min), backend post 1 s, flush wait uniform 0–10 s.

The model is a planning tool. It does not include terrain diffraction, vegetation
growth, antenna misalignment or interference from other 433 MHz users. It will
overestimate range in broken ground.

## 6. Results (SIMULATED MODEL — not field data)

### 6.1 Range and delivery

250 trials per point, three attempts per SOS. "1st" is single-attempt delivery.

| Environment | Distance | Mean RSSI | Mean SNR | Delivered (1st) | Delivered (≤3) | Median latency | p95 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Open desert | 100 m | −54.9 dBm | 10.0 dB | 100 % | 100 % | 0.66 s | 0.66 s |
| Open desert | 500 m | −72.5 dBm | 10.0 dB | 100 % | 100 % | 0.66 s | 0.66 s |
| Open desert | 1 km | −80.3 dBm | 10.0 dB | 100 % | 100 % | 0.66 s | 0.66 s |
| Open desert | 2 km | −87.6 dBm | 10.0 dB | 100 % | 100 % | 0.66 s | 0.66 s |
| Open desert | 5 km | −97.7 dBm | 10.0 dB | 100 % | 100 % | 0.66 s | 0.66 s |
| Scrub / dunes | 100 m | −65.9 dBm | 10.0 dB | 100 % | 100 % | 0.66 s | 0.66 s |
| Scrub / dunes | 500 m | −86.0 dBm | 10.0 dB | 100 % | 100 % | 0.66 s | 0.66 s |
| Scrub / dunes | 1 km | −95.3 dBm | 10.0 dB | 100 % | 100 % | 0.66 s | 0.66 s |
| Scrub / dunes | 2 km | −103.9 dBm | 9.1 dB | 100 % | 100 % | 0.66 s | 0.66 s |
| Scrub / dunes | 5 km | −115.4 dBm | 1.6 dB | 100 % | 100 % | 0.66 s | 0.66 s |
| Village / walls | 100 m | −80.8 dBm | 10.0 dB | 100 % | 100 % | 0.66 s | 0.66 s |
| Village / walls | 500 m | −104.0 dBm | 8.9 dB | 100 % | 100 % | 0.66 s | 0.66 s |
| Village / walls | 1 km | −114.1 dBm | 2.5 dB | 99.6 % | 100 % | 0.66 s | 0.66 s |
| Village / walls | 2 km | −124.0 dBm | −7.0 dB | 80.0 % | 86.0 % | 0.66 s | 6.66 s |
| Village / walls | 5 km | −138.0 dBm | −18.0 dB | 7.6 % | 15.6 % | 6.66 s | 12.66 s |

Two findings matter. First, open desert and scrub stay inside the link budget to
5 km in this model, with 13.6 dB margin at 5 km in scrub. Second, the stressed
village case collapses between 1 km and 5 km: retries help at 2 km (80 % → 86 %)
but cannot rescue 5 km, because a failed attempt is not an independent event —
the same wall blocks all three.

### 6.2 Mesh coverage and backhaul

1,500 events over 24 h in a 20×20 km area.

| Scenario | Relays | Delivered | Delivery | Median e2e | p95 | Duplicate share |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| No relay (phone only) | 0 | 0/1500 | 0.0 % | — | — | — |
| 1 relay at centre | 1 | 1400/1500 | 93.3 % | 1.66 s | 1.66 s | 0.0 % |
| 2 relays (E–W) | 2 | 1492/1500 | 99.5 % | 1.66 s | 1.66 s | 70.3 % |
| 5 relays | 5 | 1500/1500 | 100.0 % | 1.66 s | 1.66 s | 276.3 % |
| 5 relays, open desert | 5 | 1500/1500 | 100.0 % | 1.66 s | 1.66 s | 400.0 % |
| 5 relays + uplink outages | 5 | 1500/1500 | 100.0 % | 1.66 s | 1.66 s | 276.9 % |

The honest reading: coverage is a function of *how many relays see the sender*,
not of backhaul quality, because store-and-forward absorbs outages. The cost
appears as duplicate traffic — with five relays in an open area, the backend sees
five copies of one SOS. Deduplication is therefore not an optimisation; it is
required for the network to be usable.

### 6.3 [FIELD DATA] Range, delivery time and RSSI

Not measured yet. Insert the table produced by
`simulation/ingest_field_data.py`, with the raw CSV hash and the firmware
version. Delete the simulated table from the submitted paper, or keep it as a
model comparison clearly labelled.

## 7. Discussion

- **The ACK is the feature.** A sender who knows the relay heard them behaves
  differently: they stay put, they conserve battery, they stop retrying and
  clogging the channel.
- **Two-stage acknowledgement matters operationally.** "Received by relay" means
  a human is near; "delivered to rescue" means dispatch has it. Rescuers should
  treat a FORWARDED alert as real but possibly delayed.
- **Triage in the frame, not in the queue.** Encoding need in 3 bits lets the
  console sort before any human reads the text, which matters when 40 alerts
  arrive after a flood.
- **Duplicate traffic is the scaling cost.** Mesh redundancy buys delivery and
  spends channel time and backend work.

## 8. Threats to validity

- All numbers in Section 6 are model output. Path-loss exponents were chosen
  from literature and judgement, not fitted to this corridor.
- No interference, no terrain diffraction, no antenna detuning.
- The mesh model spreads events uniformly; real rescues cluster in space and
  time, which will produce worse contention.
- The Android app, dongle and relay firmware compile (and the Android codec
  tests pass) in CI, but none of them has been exercised on hardware in this
  phase; the protocol logic is tested, the radio drivers and BLE link are not.

## 9. Conclusion and future work

LIGHTINGALE shows that a 49-byte, triage-coded SOS with a radio acknowledgement
can be carried by hardware costing about 9,000 PKR, and that five relays can
cover a 400 km² area in simulation with full delivery once a relay is in range.
The next step is the field campaign: measure real RSSI, SNR and delivery time at
100 m to 5 km in three environments, then run the Quetta–Taftan pilot.

Future work: encrypt the frame with a pre-shared key and rotate it; add a
compressed position delta for multi-hop chains; add a second dongle mode so a
phone can carry another phone's message; publish a Meshtastic benchmark; and
study channel contention at realistic event rates.

## References (to complete)

1. Semtech, *SX1261/2 datasheet*, link budget and time-on-air formulas.
2. J. Gromes, *RadioLib* library documentation, version 7.8.1.
3. Meshtastic project documentation, mesh and region settings.
4. Rescue 1122 Punjab/Balochistan service reports.
5. ITU-R P.1411, propagation data for short-range outdoor links.
6. NUTECH ORIC patent guidance, provisional filing.
