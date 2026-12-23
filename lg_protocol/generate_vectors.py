"""Generate deterministic golden vectors shared by the Python, C++ and Kotlin codecs.

Run from the repository root:
    python -m lg_protocol.generate_vectors
"""

from __future__ import annotations

import json
from pathlib import Path

from .codec import (
    encode_ack,
    encode_cancel,
    encode_heartbeat,
    encode_sos,
    id_from_seed,
)
from .constants import (
    UNKNOWN_ACCURACY,
    UNKNOWN_BATTERY,
    AckStatus,
    CancelReason,
    Need,
)

HERE = Path(__file__).resolve().parent
PSK = "demo-psk-not-secret"


def build_vectors() -> dict[str, str]:
    return {
        "sos_medical": encode_sos(
            msg_id=0x1234,
            device_id=bytes.fromhex("a1b2c3"),
            need=Need.MEDICAL,
            people=2,
            battery=87,
            timestamp=1767225600,
            latitude=24.8607,
            longitude=67.0011,
            accuracy=12,
            text="need insulin",
        ).hex(),
        "sos_water_minimal": encode_sos(
            msg_id=0x0001,
            device_id=bytes.fromhex("010203"),
            need=Need.WATER,
            people=1,
            battery=UNKNOWN_BATTERY,
            timestamp=1767312000,
            latitude=27.0238,
            longitude=69.0,
            accuracy=UNKNOWN_ACCURACY,
            text="",
        ).hex(),
        "sos_urdu_mic": encode_sos(
            msg_id=0xBEEF,
            device_id=bytes.fromhex("d00d01"),
            need=Need.STRANDED,
            people=7,
            battery=9,
            timestamp=1767398400,
            latitude=31.4187,
            longitude=64.0,
            accuracy=35,
            text="\u067e\u0627\u0646\u06cc",
            psk=PSK,
        ).hex(),
        "sos_max_mic": encode_sos(
            msg_id=0xFFFF,
            device_id=bytes.fromhex("ffffff"),
            need=Need.SAFETY,
            people=7,
            battery=100,
            timestamp=0xFFFFFFFF,
            latitude=-90.0,
            longitude=180.0,
            accuracy=65534,
            text="123456789012345678901",
            psk=PSK,
        ).hex(),
        "ack_received": encode_ack(
            msg_id=0x1234,
            device_id=bytes.fromhex("a1b2c3"),
            relay_id=bytes.fromhex("c0ffee"),
            status=AckStatus.RECEIVED_BY_RELAY,
            hop_count=1,
            rssi=-108,
            snr=7,
            timestamp=1767225605,
        ).hex(),
        "ack_delivered": encode_ack(
            msg_id=0x1234,
            device_id=bytes.fromhex("a1b2c3"),
            relay_id=bytes.fromhex("c0ffee"),
            status=AckStatus.DELIVERED_TO_RESCUE,
            hop_count=2,
            rssi=-120,
            snr=-8,
            timestamp=1767225611,
        ).hex(),
        "heartbeat": encode_heartbeat(
            node_id=bytes.fromhex("c0ffee"),
            battery_pct=78,
            battery_mv=3920,
            solar_mv=5120,
            queue_len=0,
            internet_up=True,
            timestamp=1767225600,
        ).hex(),
        "cancel": encode_cancel(
            msg_id=0x1234,
            device_id=bytes.fromhex("a1b2c3"),
            reason=CancelReason.FALSE_ALARM,
        ).hex(),
        "device_id_hamza": id_from_seed("lightingale-demo-phone").hex(),
    }


def main() -> None:
    vectors = build_vectors()
    out = HERE / "vectors.json"
    out.write_text(json.dumps(vectors, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {out}")
    for key, value in vectors.items():
        n = len(value) // 2
        print(f"  {key:20s} {n:2d} bytes  {value}")


if __name__ == "__main__":
    main()
