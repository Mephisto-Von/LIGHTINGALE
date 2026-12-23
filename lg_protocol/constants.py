"""Shared constants for the LIGHTINGALE air protocol (v1).

The airborne frame is intentionally tiny: a full SOS with GPS, battery, need
code, timestamps, accuracy and up to 21 bytes of UTF-8 text fits in 49 bytes —
under the 50-byte budget in the proposal. LoRa itself wraps this payload with
its own preamble/header/CRC; the limit applies to the application payload.
"""

from __future__ import annotations

from enum import IntEnum

PROTOCOL_VERSION = 1
VERSION_SHIFT = 5
TYPE_MASK = 0x1F

MAX_SOS_FRAME_BYTES = 50
MAX_TEXT_BYTES = 21
DEFAULT_TTL = 5
MIC_BYTES = 4
GNSS_SCALE = 10_000_000
UNKNOWN_BATTERY = 255
UNKNOWN_ACCURACY = 0xFFFF


class FrameType(IntEnum):
    SOS = 0x01
    ACK = 0x02
    HEARTBEAT = 0x03
    CANCEL = 0x04


class Need(IntEnum):
    OTHER = 0
    MEDICAL = 1
    WATER = 2
    FOOD = 3
    VEHICLE = 4
    FIRE = 5
    STRANDED = 6
    SAFETY = 7


class AckStatus(IntEnum):
    RECEIVED_BY_RELAY = 0
    FORWARDED = 1
    DELIVERED_TO_RESCUE = 2
    REJECTED = 3


class CancelReason(IntEnum):
    FALSE_ALARM = 0
    NO_LONGER_NEEDED = 1
    RESOLVED = 2


NEED_LABELS: dict[int, str] = {
    Need.OTHER: "Other help",
    Need.MEDICAL: "Medical",
    Need.WATER: "Water",
    Need.FOOD: "Food",
    Need.VEHICLE: "Vehicle breakdown",
    Need.FIRE: "Fire",
    Need.STRANDED: "Stranded / lost",
    Need.SAFETY: "Safety threat",
}

# Rescue triage: critical needs jump the queue.
NEED_PRIORITY: dict[int, str] = {
    Need.OTHER: "medium",
    Need.MEDICAL: "critical",
    Need.WATER: "high",
    Need.FOOD: "high",
    Need.VEHICLE: "medium",
    Need.FIRE: "critical",
    Need.STRANDED: "high",
    Need.SAFETY: "critical",
}

PRIORITY_RANK: dict[str, int] = {"critical": 0, "high": 1, "medium": 2}

ACK_STATUS_LABELS: dict[int, str] = {
    AckStatus.RECEIVED_BY_RELAY: "Received by relay",
    AckStatus.FORWARDED: "Forwarded by relay",
    AckStatus.DELIVERED_TO_RESCUE: "Delivered to Rescue 1122",
    AckStatus.REJECTED: "Rejected",
}

CANCEL_REASON_LABELS: dict[int, str] = {
    CancelReason.FALSE_ALARM: "False alarm",
    CancelReason.NO_LONGER_NEEDED: "No longer needed",
    CancelReason.RESOLVED: "Resolved",
}

# Radio profile shared by dongle, relays and the simulator.
# 433 MHz sits in the licence-exempt ISM band used across Pakistan for low-power
# devices, and gives better foliage/terrain penetration than 868/915 MHz.
LORA_PROFILE = {
    "frequency_mhz": 433.0,
    "bandwidth_khz": 125.0,
    "spreading_factor": 9,
    "coding_rate": 5,  # 4/5
    "sync_word": 0x12,  # RadioLib private sync word (not LoRaWAN public)
    "power_dbm": 20,
    "preamble_symbols": 8,
    "crc": True,
    "header_explicit": True,
}

# BLE GATT identifiers (must match android/.../LightingaleBle.kt and dongle firmware)
BLE_SERVICE_UUID = "6c696768-7469-6e67-616c-650000000001"  # "lightingale" stylised
BLE_RX_CHAR_UUID = "6c696768-7469-6e67-616c-650000000002"  # phone -> dongle (write)
BLE_TX_CHAR_UUID = "6c696768-7469-6e67-616c-650000000003"  # dongle -> phone (notify)
BLE_STATUS_CHAR_UUID = "6c696768-7469-6e67-616c-650000000004"  # dongle status (read/notify)
