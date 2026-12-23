# Demo video script (about 3 minutes)

The proposal promises a working prototype and a demo video. This script shows
the software chain honestly: real backend, real dashboard, real protocol frames,
with the radio step marked as either physical hardware or simulated.

## Before recording

```bash
# 1. Start the backend (fresh demo data folder)
LIGHTINGALE_DATA_DIR=./demo-data python backend/run.py     # http://127.0.0.1:8000

# 2. Optional: prove the protocol with the automated demo in a second terminal
python scripts/demo.py --spawn --port 8015
```

Check that the console loads, the clock shows PKT, and the "Live" pill is green.
Close other tabs and notifications.

## Shot list

| # | Time | Show | Say |
| --- | ---: | --- | --- |
| 1 | 0:00 | Title card: LIGHTINGALE, subtitle "offline SOS over LoRa" | "No cellular. No internet on the phone. Fifty bytes of help." |
| 2 | 0:10 | Problem: map of the N-40 corridor, zoom to the empty stretch | "Six hundred kilometres of desert with no signal." |
| 3 | 0:20 | Hardware on the table: dongle, antenna, solar panel, phone | "One dongle: ESP32 and an SX1262 radio, 433 MHz, on solar." |
| 4 | 0:35 | Phone screen: hold the red button, progress ring fills, ACK appears | "Hold to send. Position, battery, need, a short note. Forty-nine bytes." |
| 5 | 0:55 | Over-the-shoulder of the working dongle and its OLED | "The dongle retries until a relay answers." |
| 6 | 1:05 | Relay board on a roof or window, OLED shows the frame count | "The relay forwards it and answers over the radio." |
| 7 | 1:20 | Laptop: console fills in, alert card at top, map marker | "Dispatch sees the position and the need in seconds." |
| 8 | 1:35 | Click the alert, timeline, press **Rescue dispatched** | "One click moves the alert through the workflow." |
| 9 | 1:50 | **Simulate SOS** popover, choose "Medical", submit | "For a dry run without hardware, the console can simulate traffic. It is labelled." |
| 10 | 2:05 | Terminal: `python scripts/demo.py --spawn --port 8015` scrolling 23 checks | "Every protocol path is covered by an automated demo: frames, ACKs, deduplication, cancel, workflow." |
| 11 | 2:20 | Dashboard on a phone width (390 px) | "The console runs on a laptop or a phone, offline." |
| 12 | 2:35 | Honest slide: what is verified, what is not | "Software is tested. Firmware and app source are written but not yet built on this machine. Field data comes next." |
| 13 | 2:50 | Close: cost, pilot plan, contact | "About nine thousand rupees per dongle. Pilot on the Quetta–Taftan route." |

## Things to avoid in the video

- Do not show a made-up RSSI or a "delivered" banner if the radio did not do it.
  If you demo without hardware, say "simulated" out loud.
- Do not cut from a failed attempt to hide it. Show the retry; it is the feature.
- Do not claim a range number. Quote the model as a model, and say the field test
  is planned.

## Optional B-roll

- Solar panel charging the dongle (LED on).
- Relay mast silhouette at dusk.
- Console left running in a tent with no internet connection.
