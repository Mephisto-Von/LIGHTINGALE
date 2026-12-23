# Field test protocol

The proposal promises range tests at 100 m, 500 m, 1 km, 2 km and 5 km, with
RSSI, SNR and delivery time. This document says exactly how to run them and how
to record the data, so the numbers can go into the paper without argument.

**The simulator does not replace this test.** `simulation/results/` holds model
output only. Real measurements go into `simulation/results/field_results.*`
through the importer.

## Equipment

| Item | Qty | Note |
| --- | ---: | --- |
| Dongle (phone + BLE) | 1 | Charged to 100 % |
| Relay with laptop or phone hotspot | 1 | Internet not needed for RSSI/SNR/delivery-time |
| Two phones: one sends, one films the ACK screen | 2 | The video is the evidence |
| GPS app or measuring tape | 1 | Mark each test point |
| Notebook + this checklist | 1 | Record on paper first |

## Test sites

Run the same sweep at **three** environments, because terrain changes everything:

1. **Open desert (flat, line of sight)** — e.g. flat ground outside Quetta.
2. **Scrub / low dunes** — low bushes, uneven sand.
3. **Village / walls / rubble** — mud-brick walls and a handheld-height dongle.
   This is the stressed case; expect failures here.

For each site, record the site name, GPS coordinates of dongle and relay,
weather, and antenna heights. Antenna height is the single biggest factor: state
it in metres.

## Procedure for each distance point

1. Put the relay at the start point. Raise its antenna to a measured height
   (record it). Power it and confirm the OLED shows the link is up.
2. Walk to the distance (100 m, 500 m, 1 km, 2 km, 5 km). Mark the point.
3. Open the app, connect the dongle, and enter a distinct note such as
   `T1 100m a1`, so the console can show which trial it was.
4. Send one SOS. Note the timestamp. Wait up to 20 s for an ACK.
5. Record: delivered (yes/no), attempts used, RSSI, SNR, time from press to ACK.
   The dongle status line and the dashboard show RSSI and SNR.
6. Repeat until you have **20 trials** at that point, with the same settings.
7. Move to the next distance and repeat.

Twenty trials per point gives a delivery probability with about ±10 % margin.

## What to record

One CSV row per trial. Copy `simulation/field_data_template.csv` and fill it:

| Column | Meaning | Example |
| --- | --- | --- |
| `timestamp` | ISO date and time of the press | `2027-01-15T14:32:10+05:00` |
| `site` | Site name | `Quetta south flats` |
| `environment` | One of `open_desert`, `scrub_dunes`, `village_walls` | `open_desert` |
| `distance_m` | Marked distance in metres | `500` |
| `test_id` | Trial label | `T1-500-03` |
| `delivered` | `1`/`0`, `yes`/`no`, `true`/`false` | `1` |
| `attempts` | 1–3 | `1` |
| `rssi_dbm` | RSSI seen at the relay | `-108` |
| `snr_db` | SNR seen at the relay | `7` |
| `delivery_time_s` | Press to ACK, seconds | `0.7` |
| `operator` | Who ran it | `HK` |
| `notes` | Anything odd | `antenna 1.2 m, light wind` |

Rules:

- Do not edit or invent rows.
- If a trial is not delivered, record `delivered=0` and leave the time empty.
- Keep the raw file; the importer hashes it so the paper can cite the exact data.

## Import the data

```bash
python simulation/ingest_field_data.py field-data/day3.csv
```

This writes `simulation/results/field_results.csv` and `field_results.json`, and
draws `docs/figures/field_vs_model_delivery.png` against the model. It refuses
the empty template, so a header-only file cannot pretend to be data.

## Success criteria

Use these to judge the prototype, not to pre-judge the measurements:

| Check | Target |
| --- | --- |
| SOS delivery at 100 m, 500 m, 1 km in open terrain | ≥ 95 % |
| SOS delivery at 2 km in open terrain | ≥ 80 % |
| SOS delivery at 5 km in open terrain | report honestly; expect it to drop |
| Press-to-ACK time in range | under 3 s median |
| False frames reaching the backend | 0 |
| Duplicate alerts in the console after one SOS | 0 |

## Safety and rules

- Do not transmit on 433 MHz until you are happy that the power level and duty
  cycle are allowed. 20 dBm in the ISM band is the usual limit; check current
  PTA rules and keep a printed copy with the test kit.
- Two people minimum for desert work: one at the relay, one with the phone.
  Keep water and a charged phone with cellular service.
- Do not test across a road or railway without a spotter.
- Log the firmware commit hash and app version with the data.
