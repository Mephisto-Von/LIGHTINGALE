from __future__ import annotations

import json
from pathlib import Path

import pytest

from lg_protocol import (
    AckStatus,
    CancelReason,
    FrameType,
    MAX_SOS_FRAME_BYTES,
    MAX_TEXT_BYTES,
    Need,
    ProtocolError,
    UNKNOWN_ACCURACY,
    UNKNOWN_BATTERY,
    clean_text,
    decode_ack,
    decode_any,
    decode_cancel,
    decode_heartbeat,
    decode_sos,
    encode_ack,
    encode_cancel,
    encode_heartbeat,
    encode_sos,
    id_from_seed,
    parse_header,
)

VECTORS = json.loads((Path(__file__).parent / "vectors.json").read_text(encoding="utf-8"))
PSK = "demo-psk-not-secret"


def test_medical_vector_is_byte_exact():
    frame = encode_sos(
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
    )
    assert frame == bytes.fromhex(VECTORS["sos_medical"])
    assert len(frame) == 36
    assert frame.hex() == "21053412a1b2c3115700b955691871d10e788eef270c000c6e65656420696e73756c696e"


def test_minimal_water_vector_is_byte_exact():
    frame = encode_sos(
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
    )
    assert frame == bytes.fromhex(VECTORS["sos_water_minimal"])
    assert len(frame) == 24


def test_all_vectors_reproducible():
    from lg_protocol.generate_vectors import build_vectors

    assert build_vectors() == VECTORS


def test_decode_sos_roundtrip_fields():
    frame = encode_sos(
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
    )
    sos = decode_sos(frame)
    assert sos.msg_id == 0x1234
    assert sos.device_id == bytes.fromhex("a1b2c3")
    assert sos.need == Need.MEDICAL
    assert sos.people == 2
    assert sos.battery == 87
    assert sos.timestamp == 1767225600
    assert sos.latitude == pytest.approx(24.8607, abs=1e-7)
    assert sos.longitude == pytest.approx(67.0011, abs=1e-7)
    assert sos.accuracy == 12
    assert sos.text == "need insulin"
    assert sos.ttl == 5
    assert sos.mic_present is False
    assert sos.mic_verified is None


def test_negative_coordinates_and_max_sizes():
    frame = encode_sos(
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
    )
    assert len(frame) == MAX_SOS_FRAME_BYTES - 1 == 49
    assert frame == bytes.fromhex(VECTORS["sos_max_mic"])
    sos = decode_sos(frame, psk=PSK)
    assert sos.latitude == -90.0
    assert sos.longitude == 180.0
    assert sos.text == "123456789012345678901"
    assert sos.mic_present and sos.mic_verified is True


def test_utf8_text_with_mic():
    frame = encode_sos(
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
    )
    assert frame == bytes.fromhex(VECTORS["sos_urdu_mic"])
    sos = decode_sos(frame, psk=PSK)
    assert sos.text == "\u067e\u0627\u0646\u06cc"
    assert sos.mic_verified is True


def test_mic_failures():
    frame = encode_sos(
        msg_id=7,
        device_id=b"\x01\x02\x03",
        need=Need.WATER,
        latitude=25.0,
        longitude=68.0,
        timestamp=100,
        psk=PSK,
    )
    with pytest.raises(ProtocolError, match="MIC"):
        decode_sos(frame, psk="wrong-key")
    with pytest.raises(ProtocolError, match="no PSK"):
        decode_sos(frame)
    tampered = bytearray(frame)
    tampered[8] ^= 0xFF  # battery field
    with pytest.raises(ProtocolError, match="MIC"):
        decode_sos(bytes(tampered), psk=PSK)


def test_require_mic_rejects_unauthenticated_when_psk_configured():
    frame = encode_sos(
        msg_id=1, device_id=b"\x01\x02\x03", need=Need.OTHER, latitude=0.0, longitude=0.0, timestamp=1
    )
    ok = decode_sos(frame)
    assert ok.mic_present is False
    with pytest.raises(ProtocolError, match="not authenticated"):
        decode_sos(frame, psk=PSK, require_mic=True)


@pytest.mark.parametrize(
    "kwargs, match",
    [
        ({"latitude": 91.0}, "latitude"),
        ({"longitude": -181.0}, "longitude"),
        ({"people": 8}, "people"),
        ({"battery": 101}, "battery"),
        ({"text": "x" * (MAX_TEXT_BYTES + 1)}, "max is 21"),
        ({"msg_id": 70000}, "uint16"),
        ({"device_id": b"\x01\x02"}, "3 bytes"),
        ({"need": 9}, "need code"),
        ({"timestamp": -1}, "uint32"),
    ],
)
def test_encode_rejects_invalid_input(kwargs, match):
    base = dict(
        msg_id=1,
        device_id=b"\x01\x02\x03",
        need=Need.WATER,
        latitude=24.0,
        longitude=67.0,
        timestamp=100,
    )
    base.update(kwargs)
    with pytest.raises(ProtocolError, match=match):
        encode_sos(**base)


def test_decode_rejects_corrupt_frames():
    good = encode_sos(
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
    )
    with pytest.raises(ProtocolError, match="shorter"):
        decode_sos(good[:10])
    with pytest.raises(ProtocolError, match="length"):
        decode_sos(good[:-1])
    bad_version = bytes([0x41]) + good[1:]
    with pytest.raises(ProtocolError, match="version"):
        decode_sos(bad_version)
    bad_type = bytes([good[0] ^ 0x03]) + good[1:]
    with pytest.raises(ProtocolError, match="not an SOS"):
        decode_sos(bad_type)
    bad_need = bytearray(good)
    bad_need[7] = (bad_need[7] & ~0x07) | 0x07
    with pytest.raises(ProtocolError, match="reserved"):
        # need code 7 is valid (SAFETY), so corrupt the reserved bit instead
        bad_need[7] |= 0x80
        decode_sos(bytes(bad_need))
    # text_len larger than the frame
    bad_len = bytearray(good)
    bad_len[23] = 21
    with pytest.raises(ProtocolError, match="length"):
        decode_sos(bytes(bad_len))
    # invalid UTF-8 in text
    bad_utf8 = bytearray(good)
    bad_utf8[24] = 0xFF
    with pytest.raises(ProtocolError, match="UTF-8"):
        decode_sos(bytes(bad_utf8))
    # bad battery encoding
    bad_battery = bytearray(good)
    bad_battery[8] = 200
    with pytest.raises(ProtocolError, match="battery"):
        decode_sos(bytes(bad_battery))
    # latitude beyond 90 degrees
    bad_lat = bytearray(good)
    bad_lat[13:17] = (950_000_000).to_bytes(4, "little", signed=True)
    with pytest.raises(ProtocolError, match="latitude"):
        decode_sos(bytes(bad_lat))


def test_frame_budget_never_exceeds_50_bytes():
    for need in Need:
        frame = encode_sos(
            msg_id=65535,
            device_id=b"\xff\xff\xff",
            need=need,
            people=7,
            battery=100,
            timestamp=0xFFFFFFFF,
            latitude=24.8607,
            longitude=67.0011,
            accuracy=65534,
            text="x" * MAX_TEXT_BYTES,
            psk=PSK,
        )
        assert len(frame) <= MAX_SOS_FRAME_BYTES
        assert decode_sos(frame, psk=PSK).need == need


def test_ack_vectors_and_roundtrip():
    frame = encode_ack(
        msg_id=0x1234,
        device_id=bytes.fromhex("a1b2c3"),
        relay_id=bytes.fromhex("c0ffee"),
        status=AckStatus.RECEIVED_BY_RELAY,
        hop_count=1,
        rssi=-108,
        snr=7,
        timestamp=1767225605,
    )
    assert frame == bytes.fromhex(VECTORS["ack_received"])
    assert len(frame) == 18
    ack = decode_ack(frame)
    assert ack.status == AckStatus.RECEIVED_BY_RELAY
    assert ack.rssi == -108 and ack.snr == 7
    assert ack.relay_id == bytes.fromhex("c0ffee")
    assert ack.timestamp == 1767225605

    delivered = decode_ack(bytes.fromhex(VECTORS["ack_delivered"]))
    assert delivered.status == AckStatus.DELIVERED_TO_RESCUE
    assert delivered.rssi == -120 and delivered.snr == -8 and delivered.hop_count == 2

    with pytest.raises(ProtocolError, match="18 bytes"):
        decode_ack(frame[:-1])
    with pytest.raises(ProtocolError, match="not a v1 ACK"):
        decode_ack(bytes([0x23]) + b"\x00" * 17)


def test_heartbeat_vector_and_roundtrip():
    frame = encode_heartbeat(
        node_id=bytes.fromhex("c0ffee"),
        battery_pct=78,
        battery_mv=3920,
        solar_mv=5120,
        queue_len=0,
        internet_up=True,
        timestamp=1767225600,
    )
    assert frame == bytes.fromhex(VECTORS["heartbeat"])
    assert len(frame) == 16
    hb = decode_heartbeat(frame)
    assert hb.node_id == bytes.fromhex("c0ffee")
    assert hb.battery_pct == 78
    assert hb.battery_mv == 3920 and hb.solar_mv == 5120
    assert hb.internet_up is True and hb.queue_len == 0
    with pytest.raises(ProtocolError, match="16 bytes"):
        decode_heartbeat(frame + b"\x00")


def test_cancel_vector_and_roundtrip():
    frame = encode_cancel(msg_id=0x1234, device_id=bytes.fromhex("a1b2c3"), reason=CancelReason.FALSE_ALARM)
    assert frame == bytes.fromhex(VECTORS["cancel"])
    cancel = decode_cancel(frame)
    assert cancel.msg_id == 0x1234 and cancel.reason == CancelReason.FALSE_ALARM
    with pytest.raises(ProtocolError, match="8 bytes"):
        decode_cancel(frame[:7])


def test_decode_any_dispatch():
    sos = decode_any(bytes.fromhex(VECTORS["sos_medical"]))
    assert sos["type"] == "sos" and sos["need_label"] == "Medical" and sos["device_id"] == "a1b2c3"
    ack = decode_any(bytes.fromhex(VECTORS["ack_delivered"]))
    assert ack["type"] == "ack" and ack["status"] == 2
    hb = decode_any(bytes.fromhex(VECTORS["heartbeat"]))
    assert hb["type"] == "heartbeat" and hb["internet_up"] is True
    cancel = decode_any(bytes.fromhex(VECTORS["cancel"]))
    assert cancel["type"] == "cancel" and cancel["reason"] == 0
    with pytest.raises(ProtocolError, match="empty"):
        decode_any(b"")
    with pytest.raises(ProtocolError, match="unknown frame type"):
        decode_any(bytes([0x2F, 0, 0]))
    with pytest.raises(ProtocolError, match="version"):
        decode_any(bytes([0x00, 1, 2]))


def test_header_helpers_and_ids():
    for ftype in FrameType:
        version, parsed = parse_header(((1 << 5) | int(ftype)) & 0xFF)
        assert version == 1 and parsed == int(ftype)
    assert id_from_seed("relay-quetta-01") == id_from_seed(b"relay-quetta-01")
    assert len(id_from_seed("x")) == 3
    assert id_from_seed("relay-quetta-01") != id_from_seed("relay-quetta-02")
    assert VECTORS["device_id_hamza"] == id_from_seed("lightingale-demo-phone").hex()


def test_clean_text():
    assert clean_text("  need\n\twater  now ") == "need water now"
    assert clean_text("a\x00b\x07c") == "abc"
    assert len(clean_text("x" * 100).encode("utf-8")) == MAX_TEXT_BYTES
    urdu = "\u067e\u0627\u0646\u06cc" * 6  # 48 bytes of UTF-8
    clipped = clean_text(urdu)
    assert len(clipped.encode("utf-8")) <= MAX_TEXT_BYTES
    clipped.encode("utf-8")  # must remain valid UTF-8
    # A cut that lands inside a multi-byte sequence yields an empty string.
    assert clean_text("\u00e9", max_bytes=1) == ""


def _sos_kwargs(**overrides):
    base = dict(
        msg_id=0x1234,
        device_id=bytes.fromhex("a1b2c3"),
        need=Need.MEDICAL,
        latitude=31.4187,
        longitude=64.0,
        timestamp=1767225600,
        battery=42,
        accuracy=35,
        people=1,
        text="",
    )
    base.update(overrides)
    return base


def test_encode_sos_rejects_invalid_fields():
    with pytest.raises(ProtocolError, match="ttl"):
        encode_sos(**_sos_kwargs(ttl=256))
    with pytest.raises(ProtocolError, match="unknown need code"):
        encode_sos(**_sos_kwargs(need=99))
    with pytest.raises(ProtocolError, match="msg_id"):
        encode_sos(**_sos_kwargs(msg_id=0x10000))
    with pytest.raises(ProtocolError, match="device_id must be exactly 3 bytes"):
        encode_sos(**_sos_kwargs(device_id=b"\x01\x02"))
    with pytest.raises(ProtocolError, match="latitude out of range"):
        encode_sos(**_sos_kwargs(latitude=90.5))
    with pytest.raises(ProtocolError, match="longitude out of range"):
        encode_sos(**_sos_kwargs(longitude=-180.5))
    with pytest.raises(ProtocolError, match="people"):
        encode_sos(**_sos_kwargs(people=8))
    with pytest.raises(ProtocolError, match="battery"):
        encode_sos(**_sos_kwargs(battery=101))
    with pytest.raises(ProtocolError, match="accuracy"):
        encode_sos(**_sos_kwargs(accuracy=0x10000))
    with pytest.raises(ProtocolError, match="timestamp"):
        encode_sos(**_sos_kwargs(timestamp=2**32))
    with pytest.raises(ProtocolError, match="text is 22 UTF-8 bytes"):
        encode_sos(**_sos_kwargs(text="x" * 22))


def test_decode_sos_rejects_malformed_frames():
    frame = bytes.fromhex(VECTORS["sos_medical"])
    with pytest.raises(ProtocolError, match="shorter than 24 bytes"):
        decode_sos(frame[:23])

    bad_version = bytearray(frame)
    bad_version[0] = 0x01  # version 0, type SOS
    with pytest.raises(ProtocolError, match="unsupported protocol version 0"):
        decode_sos(bad_version)

    wrong_type = bytearray(frame)
    wrong_type[0] = (1 << 5) | int(FrameType.ACK)
    with pytest.raises(ProtocolError, match="not an SOS frame"):
        decode_sos(wrong_type)

    reserved = bytearray(frame)
    reserved[7] |= 0x80
    with pytest.raises(ProtocolError, match="reserved need_flags"):
        decode_sos(reserved)

    bad_len = bytearray(frame[:24])
    bad_len[23] = MAX_TEXT_BYTES + 1
    with pytest.raises(ProtocolError, match="exceeds"):
        decode_sos(bad_len)

    bad_battery = bytearray(frame)
    bad_battery[8] = 200
    with pytest.raises(ProtocolError, match="battery percent out of range"):
        decode_sos(bad_battery)

    bad_lat = bytearray(frame)
    bad_lat[13:17] = (900_000_001).to_bytes(4, "little", signed=True)
    with pytest.raises(ProtocolError, match="latitude out of range"):
        decode_sos(bad_lat)

    bad_lon = bytearray(frame)
    bad_lon[17:21] = (1_800_000_001).to_bytes(4, "little", signed=True)
    with pytest.raises(ProtocolError, match="longitude out of range"):
        decode_sos(bad_lon)

    bad_utf8 = bytearray(encode_sos(**_sos_kwargs(text="a")))
    bad_utf8[24] = 0xFF
    with pytest.raises(ProtocolError, match="not valid UTF-8"):
        decode_sos(bad_utf8)

    bad_mic = bytearray(encode_sos(**_sos_kwargs(psk=PSK)))
    bad_mic[-1] ^= 0xFF
    with pytest.raises(ProtocolError, match="MIC verification failed"):
        decode_sos(bad_mic, psk=PSK)


def test_sos_mic_requirements():
    plain = encode_sos(**_sos_kwargs(text="no mic"))
    with_mic = encode_sos(**_sos_kwargs(text="with mic", psk=PSK))
    assert len(with_mic) == 24 + len("with mic") + 4

    decoded = decode_sos(with_mic, psk=PSK)
    assert decoded.mic_present is True and decoded.mic_verified is True and decoded.text == "with mic"
    assert decode_sos(with_mic, psk=PSK.encode()).mic_verified is True

    with pytest.raises(ProtocolError, match="no PSK was supplied"):
        decode_sos(with_mic)
    with pytest.raises(ProtocolError, match="not authenticated"):
        decode_sos(plain, psk=PSK, require_mic=True)
    with pytest.raises(ProtocolError, match="no PSK was supplied"):
        decode_any(with_mic)


def test_ack_heartbeat_cancel_reject_invalid_frames():
    ack = bytes.fromhex(VECTORS["ack_delivered"])
    bad_ack_type = bytearray(ack)
    bad_ack_type[0] = (1 << 5) | int(FrameType.SOS)
    with pytest.raises(ProtocolError, match="not a v1 ACK"):
        decode_ack(bad_ack_type)
    bad_ack_status = bytearray(ack)
    bad_ack_status[10] = 99
    with pytest.raises(ProtocolError, match="unknown ACK status 99"):
        decode_ack(bad_ack_status)

    hb = bytes.fromhex(VECTORS["heartbeat"])
    bad_hb_type = bytearray(hb)
    bad_hb_type[0] = (1 << 5) | int(FrameType.SOS)
    with pytest.raises(ProtocolError, match="not a v1 HEARTBEAT"):
        decode_heartbeat(bad_hb_type)

    cancel = bytes.fromhex(VECTORS["cancel"])
    bad_cancel_type = bytearray(cancel)
    bad_cancel_type[0] = (1 << 5) | int(FrameType.SOS)
    with pytest.raises(ProtocolError, match="not a v1 CANCEL"):
        decode_cancel(bad_cancel_type)
    bad_cancel_reason = bytearray(cancel)
    bad_cancel_reason[7] = 9
    with pytest.raises(ProtocolError, match="unknown cancel reason 9"):
        decode_cancel(bad_cancel_reason)
