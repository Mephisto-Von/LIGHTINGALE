"""Reference implementation of the LIGHTINGALE v1 air protocol.

Frame layouts are little-endian. See ``docs/protocol.md`` for the byte tables.

SOS (type 0x01), 24 bytes + 0..21 bytes text + optional 4-byte MIC (<= 49 bytes)::

    0      header      (version << 5) | type
    1      ttl         hops remaining (sender sets 5)
    2..3   msg_id      uint16, unique per device (wraps)
    4..6   device_id   3 bytes, first 3 bytes of SHA-256(installation seed)
    7      need_flags  bits0-2 need, bits3-5 people (0 unknown, 7 = 7+), bit6 MIC present
    8      battery     percent 0..100, 255 unknown
    9..12  timestamp   uint32 unix seconds (sender clock)
    13..16 latitude    int32 degrees * 1e7
    17..20 longitude   int32 degrees * 1e7
    21..22 accuracy    uint16 metres, 65535 unknown
    23     text_len    0..21 bytes of UTF-8 follow
    24..   text        UTF-8, may be empty
    end-4  mic         optional, HMAC-SHA256(psk, preceding bytes)[:4]
"""

from __future__ import annotations

import hashlib
import hmac
import struct
from dataclasses import dataclass
from typing import Any

from .constants import (
    DEFAULT_TTL,
    GNSS_SCALE,
    MAX_SOS_FRAME_BYTES,
    MAX_TEXT_BYTES,
    MIC_BYTES,
    PROTOCOL_VERSION,
    TYPE_MASK,
    UNKNOWN_ACCURACY,
    UNKNOWN_BATTERY,
    VERSION_SHIFT,
    AckStatus,
    CancelReason,
    FrameType,
    Need,
)


class ProtocolError(ValueError):
    """Raised when a frame cannot be encoded or decoded."""


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #


def make_header(frame_type: FrameType | int) -> int:
    return ((PROTOCOL_VERSION & 0x07) << VERSION_SHIFT) | (int(frame_type) & TYPE_MASK)


def parse_header(header: int) -> tuple[int, int]:
    return (header >> VERSION_SHIFT) & 0x07, header & TYPE_MASK


def id_from_seed(seed: str | bytes) -> bytes:
    """Derive a stable 3-byte id from an arbitrary seed (phone install id, relay name...)."""
    if isinstance(seed, str):
        seed = seed.encode("utf-8")
    return hashlib.sha256(b"lightingale-id:" + seed).digest()[:3]


def _check_id3(value: bytes, name: str) -> bytes:
    if not isinstance(value, (bytes, bytearray)) or len(value) != 3:
        raise ProtocolError(f"{name} must be exactly 3 bytes")
    return bytes(value)


def _check_u16(value: int, name: str) -> int:
    if not 0 <= int(value) <= 0xFFFF:
        raise ProtocolError(f"{name} must fit in uint16")
    return int(value)


def _check_ttl(ttl: int) -> int:
    if not 0 <= int(ttl) <= 255:
        raise ProtocolError("ttl must be 0..255")
    return int(ttl)


def _check_need(need: Need | int) -> Need:
    try:
        return Need(int(need))
    except ValueError as exc:
        raise ProtocolError(f"unknown need code: {need}") from exc


def _encode_text(text: str) -> bytes:
    raw = (text or "").encode("utf-8")
    if len(raw) > MAX_TEXT_BYTES:
        raise ProtocolError(f"text is {len(raw)} UTF-8 bytes; max is {MAX_TEXT_BYTES}")
    return raw


def clean_text(text: str, *, max_bytes: int = MAX_TEXT_BYTES) -> str:
    """Collapse whitespace, drop control characters and clip on a UTF-8 boundary."""
    text = " ".join(str(text or "").split())
    text = "".join(ch for ch in text if ch.isprintable())
    raw = text.encode("utf-8")
    if len(raw) <= max_bytes:
        return text
    raw = raw[:max_bytes]
    # drop any partial multi-byte sequence at the cut
    while raw:
        try:
            return raw.decode("utf-8")
        except UnicodeDecodeError:
            raw = raw[:-1]
    return ""


def _compute_mic(body: bytes, psk: bytes) -> bytes:
    return hmac.new(psk, body, hashlib.sha256).digest()[:MIC_BYTES]


# --------------------------------------------------------------------------- #
# SOS
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class SosFrame:
    msg_id: int
    device_id: bytes
    need: Need
    people: int
    battery: int
    timestamp: int
    latitude: float
    longitude: float
    accuracy: int
    text: str
    ttl: int = DEFAULT_TTL
    mic_present: bool = False
    mic_verified: bool | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "type": "sos",
            "msg_id": self.msg_id,
            "device_id": self.device_id.hex(),
            "need": int(self.need),
            "need_label": {
                0: "Other help",
                1: "Medical",
                2: "Water",
                3: "Food",
                4: "Vehicle breakdown",
                5: "Fire",
                6: "Stranded / lost",
                7: "Safety threat",
            }[int(self.need)],
            "people": self.people,
            "battery": None if self.battery == UNKNOWN_BATTERY else self.battery,
            "timestamp": self.timestamp,
            "latitude": self.latitude,
            "longitude": self.longitude,
            "accuracy_m": None if self.accuracy == UNKNOWN_ACCURACY else self.accuracy,
            "text": self.text,
            "ttl": self.ttl,
            "mic_present": self.mic_present,
        }


def encode_sos(
    *,
    msg_id: int,
    device_id: bytes,
    need: Need | int,
    latitude: float,
    longitude: float,
    timestamp: int,
    battery: int = UNKNOWN_BATTERY,
    accuracy: int = UNKNOWN_ACCURACY,
    people: int = 1,
    text: str = "",
    ttl: int = DEFAULT_TTL,
    psk: bytes | str | None = None,
) -> bytes:
    """Encode an SOS frame. Pass ``psk`` to append a 4-byte truncated HMAC."""
    need = _check_need(need)
    msg_id = _check_u16(msg_id, "msg_id")
    device_id = _check_id3(device_id, "device_id")
    ttl = _check_ttl(ttl)
    if not -90.0 <= latitude <= 90.0:
        raise ProtocolError("latitude out of range")
    if not -180.0 <= longitude <= 180.0:
        raise ProtocolError("longitude out of range")
    if not 0 <= int(people) <= 7:
        raise ProtocolError("people must be 0..7 (7 means 7+)")
    if not 0 <= int(battery) <= 100 and int(battery) != UNKNOWN_BATTERY:
        raise ProtocolError("battery must be 0..100 or 255 (unknown)")
    if not 0 <= int(accuracy) <= 0xFFFF:
        raise ProtocolError("accuracy must fit in uint16")
    if not 0 <= int(timestamp) <= 0xFFFFFFFF:
        raise ProtocolError("timestamp must fit in uint32 (unix seconds)")
    text_raw = _encode_text(text)
    if len(text_raw) > 255:  # defensive, MAX_TEXT_BYTES is far smaller
        raise ProtocolError("text too long")

    mic = psk is not None
    need_flags = int(need) | ((int(people) & 0x07) << 3) | ((1 if mic else 0) << 6)
    body = struct.pack(
        "<BBH3sBBIiiHB",
        make_header(FrameType.SOS),
        ttl,
        msg_id,
        device_id,
        need_flags,
        int(battery),
        int(timestamp),
        round(latitude * GNSS_SCALE),
        round(longitude * GNSS_SCALE),
        int(accuracy),
        len(text_raw),
    ) + text_raw
    if mic:
        key = psk.encode("utf-8") if isinstance(psk, str) else psk
        body += _compute_mic(body, key)
    if len(body) > MAX_SOS_FRAME_BYTES:
        raise ProtocolError(f"SOS frame is {len(body)} bytes; max is {MAX_SOS_FRAME_BYTES}")
    return body


def decode_sos(data: bytes, *, psk: bytes | str | None = None, require_mic: bool = False) -> SosFrame:
    data = bytes(data)
    if len(data) < 24:
        raise ProtocolError("SOS frame shorter than 24 bytes")
    version, ftype = parse_header(data[0])
    if version != PROTOCOL_VERSION:
        raise ProtocolError(f"unsupported protocol version {version}")
    if ftype != FrameType.SOS:
        raise ProtocolError(f"not an SOS frame (type 0x{ftype:02x})")
    ttl, msg_id, device_id, need_flags, battery, timestamp, lat_raw, lon_raw, accuracy, text_len = (
        struct.unpack_from("<BH3sBBIiiHB", data, 1)
    )
    need_code = need_flags & 0x07
    people = (need_flags >> 3) & 0x07
    mic_present = bool((need_flags >> 6) & 0x01)
    reserved = (need_flags >> 7) & 0x01
    if reserved:
        raise ProtocolError("reserved need_flags bit is set")
    try:
        need = Need(need_code)
    except ValueError as exc:
        raise ProtocolError(f"unknown need code {need_code}") from exc
    if text_len > MAX_TEXT_BYTES:
        raise ProtocolError(f"text_len {text_len} exceeds {MAX_TEXT_BYTES}")
    expected = 24 + text_len + (MIC_BYTES if mic_present else 0)
    if len(data) != expected:
        raise ProtocolError(f"SOS frame length {len(data)} does not match expected {expected}")
    if len(data) > MAX_SOS_FRAME_BYTES:
        raise ProtocolError(f"SOS frame exceeds {MAX_SOS_FRAME_BYTES} bytes")
    if battery > 100 and battery != UNKNOWN_BATTERY:
        raise ProtocolError("battery percent out of range")
    if not -900_000_000 <= lat_raw <= 900_000_000:
        raise ProtocolError("latitude out of range")
    if not -1_800_000_000 <= lon_raw <= 1_800_000_000:
        raise ProtocolError("longitude out of range")
    text_raw = data[24 : 24 + text_len]
    try:
        text = text_raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ProtocolError("text is not valid UTF-8") from exc

    mic_verified: bool | None = None
    if mic_present:
        key = psk.encode("utf-8") if isinstance(psk, str) else psk
        if key is None:
            raise ProtocolError("SOS frame carries a MIC but no PSK was supplied")
        body, mic = data[:-MIC_BYTES], data[-MIC_BYTES:]
        mic_verified = hmac.compare_digest(_compute_mic(body, key), mic)
        if not mic_verified:
            raise ProtocolError("SOS frame MIC verification failed")
    elif require_mic and psk is not None:
        raise ProtocolError("SOS frame is not authenticated (missing MIC)")

    return SosFrame(
        msg_id=msg_id,
        device_id=device_id,
        need=need,
        people=people,
        battery=battery,
        timestamp=timestamp,
        latitude=lat_raw / GNSS_SCALE,
        longitude=lon_raw / GNSS_SCALE,
        accuracy=accuracy,
        text=text,
        ttl=ttl,
        mic_present=mic_present,
        mic_verified=mic_verified,
    )


# --------------------------------------------------------------------------- #
# ACK
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class AckFrame:
    msg_id: int
    device_id: bytes
    relay_id: bytes
    status: AckStatus
    hop_count: int
    rssi: int
    snr: int
    timestamp: int
    ttl: int = 1


ACK_FORMAT = "<BBH3s3sBBbbI"
ACK_LENGTH = struct.calcsize(ACK_FORMAT)  # 18


def encode_ack(
    *,
    msg_id: int,
    device_id: bytes,
    relay_id: bytes,
    status: AckStatus | int = AckStatus.RECEIVED_BY_RELAY,
    hop_count: int = 1,
    rssi: int = -127,
    snr: int = 0,
    timestamp: int = 0,
    ttl: int = 1,
) -> bytes:
    return struct.pack(
        ACK_FORMAT,
        make_header(FrameType.ACK),
        _check_ttl(ttl),
        _check_u16(msg_id, "msg_id"),
        _check_id3(device_id, "device_id"),
        _check_id3(relay_id, "relay_id"),
        int(AckStatus(status)),
        max(0, min(255, int(hop_count))),
        max(-128, min(127, int(rssi))),
        max(-128, min(127, int(snr))),
        int(timestamp) & 0xFFFFFFFF,
    )


def decode_ack(data: bytes) -> AckFrame:
    data = bytes(data)
    if len(data) != ACK_LENGTH:
        raise ProtocolError(f"ACK frame must be {ACK_LENGTH} bytes, got {len(data)}")
    header, ttl, msg_id, device_id, relay_id, status, hop_count, rssi, snr, timestamp = struct.unpack(
        ACK_FORMAT, data
    )
    version, ftype = parse_header(header)
    if version != PROTOCOL_VERSION or ftype != FrameType.ACK:
        raise ProtocolError("not a v1 ACK frame")
    try:
        status_enum = AckStatus(status)
    except ValueError as exc:
        raise ProtocolError(f"unknown ACK status {status}") from exc
    return AckFrame(
        msg_id=msg_id,
        device_id=device_id,
        relay_id=relay_id,
        status=status_enum,
        hop_count=hop_count,
        rssi=rssi,
        snr=snr,
        timestamp=timestamp,
        ttl=ttl,
    )


# --------------------------------------------------------------------------- #
# HEARTBEAT (node status)
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class HeartbeatFrame:
    node_id: bytes
    battery_pct: int
    battery_mv: int
    solar_mv: int
    queue_len: int
    internet_up: bool
    timestamp: int
    ttl: int = 1


HEARTBEAT_FORMAT = "<BB3sBHHBBI"
HEARTBEAT_LENGTH = struct.calcsize(HEARTBEAT_FORMAT)  # 16


def encode_heartbeat(
    *,
    node_id: bytes,
    battery_pct: int = UNKNOWN_BATTERY,
    battery_mv: int = 0,
    solar_mv: int = 0,
    queue_len: int = 0,
    internet_up: bool = False,
    timestamp: int = 0,
    ttl: int = 1,
) -> bytes:
    return struct.pack(
        HEARTBEAT_FORMAT,
        make_header(FrameType.HEARTBEAT),
        _check_ttl(ttl),
        _check_id3(node_id, "node_id"),
        int(battery_pct),
        int(battery_mv) & 0xFFFF,
        int(solar_mv) & 0xFFFF,
        int(queue_len) & 0xFF,
        1 if internet_up else 0,
        int(timestamp) & 0xFFFFFFFF,
    )


def decode_heartbeat(data: bytes) -> HeartbeatFrame:
    data = bytes(data)
    if len(data) != HEARTBEAT_LENGTH:
        raise ProtocolError(f"HEARTBEAT frame must be {HEARTBEAT_LENGTH} bytes, got {len(data)}")
    header, ttl, node_id, battery_pct, battery_mv, solar_mv, queue_len, internet_up, timestamp = struct.unpack(
        HEARTBEAT_FORMAT, data
    )
    version, ftype = parse_header(header)
    if version != PROTOCOL_VERSION or ftype != FrameType.HEARTBEAT:
        raise ProtocolError("not a v1 HEARTBEAT frame")
    return HeartbeatFrame(
        node_id=node_id,
        battery_pct=battery_pct,
        battery_mv=battery_mv,
        solar_mv=solar_mv,
        queue_len=queue_len,
        internet_up=bool(internet_up),
        timestamp=timestamp,
        ttl=ttl,
    )


# --------------------------------------------------------------------------- #
# CANCEL
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class CancelFrame:
    msg_id: int
    device_id: bytes
    reason: CancelReason
    ttl: int = DEFAULT_TTL


CANCEL_FORMAT = "<BBH3sB"
CANCEL_LENGTH = struct.calcsize(CANCEL_FORMAT)  # 8


def encode_cancel(*, msg_id: int, device_id: bytes, reason: CancelReason | int = 0, ttl: int = DEFAULT_TTL) -> bytes:
    return struct.pack(
        CANCEL_FORMAT,
        make_header(FrameType.CANCEL),
        _check_ttl(ttl),
        _check_u16(msg_id, "msg_id"),
        _check_id3(device_id, "device_id"),
        int(CancelReason(reason)),
    )


def decode_cancel(data: bytes) -> CancelFrame:
    data = bytes(data)
    if len(data) != CANCEL_LENGTH:
        raise ProtocolError(f"CANCEL frame must be {CANCEL_LENGTH} bytes, got {len(data)}")
    header, ttl, msg_id, device_id, reason = struct.unpack(CANCEL_FORMAT, data)
    version, ftype = parse_header(header)
    if version != PROTOCOL_VERSION or ftype != FrameType.CANCEL:
        raise ProtocolError("not a v1 CANCEL frame")
    try:
        reason_enum = CancelReason(reason)
    except ValueError as exc:
        raise ProtocolError(f"unknown cancel reason {reason}") from exc
    return CancelFrame(msg_id=msg_id, device_id=device_id, reason=reason_enum, ttl=ttl)


# --------------------------------------------------------------------------- #
# Generic dispatch
# --------------------------------------------------------------------------- #


def decode_any(data: bytes, *, psk: bytes | str | None = None, require_mic: bool = False) -> dict[str, Any]:
    """Decode any v1 frame into a plain dictionary (used by relays, backend, simulators)."""
    data = bytes(data)
    if not data:
        raise ProtocolError("empty frame")
    version, ftype = parse_header(data[0])
    if version != PROTOCOL_VERSION:
        raise ProtocolError(f"unsupported protocol version {version}")
    try:
        frame_type = FrameType(ftype)
    except ValueError as exc:
        raise ProtocolError(f"unknown frame type 0x{ftype:02x}") from exc
    if frame_type is FrameType.SOS:
        return decode_sos(data, psk=psk, require_mic=require_mic).to_dict()
    if frame_type is FrameType.ACK:
        ack = decode_ack(data)
        return {
            "type": "ack",
            "msg_id": ack.msg_id,
            "device_id": ack.device_id.hex(),
            "relay_id": ack.relay_id.hex(),
            "status": int(ack.status),
            "hop_count": ack.hop_count,
            "rssi": ack.rssi,
            "snr": ack.snr,
            "timestamp": ack.timestamp,
            "ttl": ack.ttl,
        }
    if frame_type is FrameType.HEARTBEAT:
        hb = decode_heartbeat(data)
        return {
            "type": "heartbeat",
            "node_id": hb.node_id.hex(),
            "battery_pct": None if hb.battery_pct == UNKNOWN_BATTERY else hb.battery_pct,
            "battery_mv": hb.battery_mv,
            "solar_mv": hb.solar_mv,
            "queue_len": hb.queue_len,
            "internet_up": hb.internet_up,
            "timestamp": hb.timestamp,
            "ttl": hb.ttl,
        }
    cancel = decode_cancel(data)
    return {
        "type": "cancel",
        "msg_id": cancel.msg_id,
        "device_id": cancel.device_id.hex(),
        "reason": int(cancel.reason),
        "ttl": cancel.ttl,
    }
