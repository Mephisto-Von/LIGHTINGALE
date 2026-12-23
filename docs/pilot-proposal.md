# Pilot proposal: LIGHTINGALE on the Quetta–Taftan corridor

## The problem

The N-40 highway from Quetta to Taftan runs about 630 km across Balochistan,
through Nushki, Dalbandin, Yakmach and Taftan. Long stretches have no cellular
coverage. A broken-down vehicle, a medical emergency or a flash flood on that
road can mean a wait of hours before anyone knows where the people are. Rescue
1122 can respond quickly when it gets a location; the gap is the first message,
not the ambulance.

## The idea

Give a dongle to a group of volunteers, transporters and check posts along the
route. A person in trouble sends a 24–49 byte SOS with a position from their own
phone over Bluetooth. The dongle sends it over 433 MHz LoRa to the nearest relay
with internet, which forwards it to the Rescue 1122 console. The phone gets an
ACK over the radio, so the sender knows the message was received.

Cost per dongle is about 9,000 PKR (see `docs/bom.md`). No cellular subscription,
no SIM, no monthly fee.

## Scope of the pilot

| Item | Plan |
| --- | --- |
| Route | Quetta → Nushki → Dalbandin → Yakmach → Taftan (N-40) |
| Relay sites | 5, one per town, on an existing volunteer or check-post roof |
| Dongles | 20, for transport vehicles and volunteer responders |
| Duration | 3 months |
| Users | Rescue 1122 district staff, Levies/check posts, volunteer drivers |
| Success metric | ≥ 80 % of test SOS messages delivered to the console with position under 5 km, median press-to-console time under 10 s |

## Phases

**Phase 0 — bench (2 weeks).** Two boards, phone, backend, dashboard. Prove the
whole chain with a local relay. This repository is that phase.

**Phase 1 — field measurement (3 weeks).** Range tests per
`docs/field-test-protocol.md` at three environments. Produce the real results
table and figure that the paper needs.

**Phase 2 — relay installation (3 weeks).** Five sites, each with a mast, a
relay, and a named local custodian. Test each site from the road at 1 km, 2 km
and 5 km.

**Phase 3 — live pilot (3 months).** 20 dongles in use. Weekly console review:
messages per week, delivery rate, false alarms, relay uptime, dongle battery
health.

**Phase 4 — report.** Results, lessons, cost per delivered alert, and a decision
on scaling to the rest of Balochistan.

## What the pilot must measure

- Messages sent, delivered, and acknowledged at each stage.
- Time from press to relay ACK, and press to console.
- Relay uptime, including power cuts.
- False alarms and how they were cancelled.
- Dongle battery and solar behaviour over 3 months of desert sun.

## Partners and approvals

| Partner | Role |
| --- | --- |
| Rescue 1122 (Balochistan) | Receives alerts, gives dispatch feedback |
| District administration | Site permissions, custodian nomination |
| NUTECH / ORIC | Project host, ethics, patent filing |
| PTA | Radio type approval and 433 MHz operating conditions |
| Local volunteers | Relay custodians, first-line maintenance |

## Risks

| Risk | Mitigation |
| --- | --- |
| No internet at a relay site | Store-and-forward queue; move the relay, or add a second one |
| Solar/battery failure | Measured power budget, spare cells, monthly check |
| False alarms | Hold-to-send, cancel frame, console workflow |
| Radio interference on 433 MHz | Private sync word, TTL, deduplication in the backend |
| Vandalism or theft | Low-value hardware, community custodians, sealed boxes |
| Regulatory objection | Written PTA guidance before any installation |

## Budget outline

About 392,500 PKR for five sites and twenty dongles, including travel for two
field campaigns. See `docs/bom.md` for the line items. This excludes staff time,
which is the larger real cost.

## What this pilot does not do

- It does not cover every road in Balochistan; five relays give coverage on one
  corridor.
- It does not replace Rescue 1122's own radio system.
- It does not carry voice. Text only, 21 bytes of it.
- It does not encrypt traffic. Encryption is future work.
