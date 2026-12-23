from __future__ import annotations

import asyncio
import csv
import io
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app.main import create_app
from lg_protocol import (
    AckStatus,
    CancelReason,
    Need,
    decode_ack,
    decode_any,
    encode_cancel,
    encode_heartbeat,
    encode_sos,
)

TOKEN = "test-token"
RELAY_A = "c0ffee"
RELAY_B = "abc123"
DEVICE = bytes.fromhex("a1b2c3")
HEADERS = {"X-Relay-Token": TOKEN}


def make_sos(**overrides) -> bytes:
    params = dict(
        msg_id=0x1234,
        device_id=DEVICE,
        need=Need.MEDICAL,
        latitude=24.8607,
        longitude=67.0011,
        timestamp=1767225600,
        battery=87,
        accuracy=12,
        people=2,
        text="need insulin",
    )
    params.update(overrides)
    return encode_sos(**params)


def post_frame(client, frame: bytes, relay_id: str = RELAY_A, token: str | None = TOKEN, **extra):
    headers = {"X-Relay-Token": token} if token is not None else {}
    body = {"relay_id": relay_id, "frame": frame.hex(), "rssi": -108, "snr": 6.5, "hop_count": 1}
    body.update(extra)
    return client.post("/api/v1/relay/frames", json=body, headers=headers)


# --------------------------------------------------------------------------- #
# System
# --------------------------------------------------------------------------- #


def test_health(client):
    response = client.get("/api/v1/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok" and body["db"] == "ok"
    assert body["service"] == "lightingale-bridge"
    assert body["demo_enabled"] is True
    assert body["auth_required"] is True


def test_root_serves_console(client):
    response = client.get("/")
    assert response.status_code == 200
    assert "text/html" in response.headers["content-type"]
    assert "Lightingale" in response.text


# --------------------------------------------------------------------------- #
# Relay ingest
# --------------------------------------------------------------------------- #


def test_relay_auth_required(client):
    frame = make_sos()
    assert post_frame(client, frame, token=None).status_code == 401
    assert post_frame(client, frame, token="wrong-token").status_code == 401
    ok = post_frame(client, frame)
    assert ok.status_code == 200, ok.text


def test_relay_auth_accepts_bearer_header(client):
    frame = make_sos()
    response = client.post(
        "/api/v1/relay/frames",
        json={"relay_id": RELAY_A, "frame": frame.hex()},
        headers={"Authorization": f"Bearer {TOKEN}"},
    )
    assert response.status_code == 200


def test_ingest_sos_creates_alert_and_ack(client):
    response = post_frame(client, make_sos())
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["created"] is True and body["duplicate"] is False
    assert body["type"] == "sos"
    assert body["ack_status"] == int(AckStatus.DELIVERED_TO_RESCUE)

    alert = body["alert"]
    assert alert["id"] == body["alert_id"]
    assert alert["need"] == int(Need.MEDICAL)
    assert alert["need_label"] == "Medical"
    assert alert["priority"] == "critical"
    assert alert["people"] == 2
    assert alert["battery"] == 87
    assert alert["latitude"] == pytest.approx(24.8607)
    assert alert["longitude"] == pytest.approx(67.0011)
    assert alert["accuracy_m"] == 12
    assert alert["text"] == "need insulin"
    assert alert["status"] == "new"
    assert alert["source"] == "lora"
    assert alert["relay_id"] == RELAY_A
    assert alert["device_id"] == "a1b2c3"
    assert alert["rssi"] == -108 and alert["snr"] == 6.5
    assert alert["hops"] == 1 and alert["duplicates"] == 0

    ack = decode_ack(bytes.fromhex(body["ack_frame"]))
    assert ack.status == AckStatus.DELIVERED_TO_RESCUE
    assert ack.msg_id == 0x1234
    assert ack.device_id == DEVICE
    assert ack.relay_id == bytes.fromhex(RELAY_A)
    assert ack.rssi == -108 and ack.snr == 6

    listing = client.get("/api/v1/alerts").json()
    assert listing["count"] == 1

    detail = client.get(f"/api/v1/alerts/{body['alert_id']}").json()
    kinds = [event["kind"] for event in detail["events"]]
    assert "created" in kinds and "forwarded" in kinds
    assert detail["relay_name"] == f"Relay {RELAY_A}"

    nodes = {n["id"]: n for n in client.get("/api/v1/nodes").json()["nodes"]}
    assert nodes[RELAY_A]["kind"] == "relay" and nodes[RELAY_A]["online"] is True
    assert nodes["a1b2c3"]["kind"] == "phone" and nodes["a1b2c3"]["battery_pct"] == 87


def test_duplicate_from_second_relay_is_deduplicated(client):
    frame = make_sos()
    first = post_frame(client, frame, relay_id=RELAY_A).json()
    second = post_frame(client, frame, relay_id=RELAY_B, rssi=-101, snr=9.0).json()
    assert second["created"] is False and second["duplicate"] is True
    assert second["alert_id"] == first["alert_id"]
    detail = client.get(f"/api/v1/alerts/{first['alert_id']}").json()
    assert detail["duplicates"] == 1
    assert any(e["kind"] == "duplicate" and RELAY_B in e["detail"] for e in detail["events"])
    assert client.get("/api/v1/alerts").json()["count"] == 1
    stats = client.get("/api/v1/stats").json()
    assert stats["duplicates"] == 1
    assert stats["total_alerts"] == 1
    nodes = {n["id"] for n in client.get("/api/v1/nodes").json()["nodes"]}
    assert RELAY_B in nodes


def test_same_msg_id_with_new_timestamp_is_new_alert(client):
    first = post_frame(client, make_sos()).json()
    second = post_frame(client, make_sos(timestamp=1767225700)).json()
    assert second["created"] is True and second["alert_id"] != first["alert_id"]


def test_minimal_frame_unknowns_are_null(client):
    frame = encode_sos(
        msg_id=1,
        device_id=DEVICE,
        need=Need.WATER,
        latitude=27.0238,
        longitude=69.0,
        timestamp=1767312000,
        battery=255,
        accuracy=0xFFFF,
        people=1,
        text="",
    )
    body = post_frame(client, frame).json()
    alert = body["alert"]
    assert alert["battery"] is None
    assert alert["accuracy_m"] is None
    assert alert["text"] == ""
    assert alert["need_label"] == "Water"
    assert alert["priority"] == "high"


@pytest.mark.parametrize(
    "frame_hex",
    ["", "zz", "abc", "2100", "21053412a1b2c3", "ff" * 24],
)
def test_invalid_frames_rejected(client, frame_hex):
    response = client.post(
        "/api/v1/relay/frames",
        json={"relay_id": RELAY_A, "frame": frame_hex},
        headers=HEADERS,
    )
    assert response.status_code == 422


def test_bad_relay_id_rejected_by_schema(client):
    response = client.post(
        "/api/v1/relay/frames",
        json={"relay_id": "XYZ", "frame": make_sos().hex()},
        headers=HEADERS,
    )
    assert response.status_code == 422


def test_heartbeat_creates_and_updates_node(client):
    frame = encode_heartbeat(
        node_id=bytes.fromhex(RELAY_A),
        battery_pct=78,
        battery_mv=3920,
        solar_mv=5120,
        queue_len=2,
        internet_up=True,
        timestamp=1767225600,
    )
    first = post_frame(client, frame, relay_id=RELAY_A)
    assert first.status_code == 200
    body = first.json()
    assert body["type"] == "heartbeat"
    node = body["node"]
    assert node["kind"] == "relay"
    assert node["battery_pct"] == 78 and node["battery_mv"] == 3920 and node["solar_mv"] == 5120
    assert node["queue_len"] == 2 and node["internet_up"] is True and node["online"] is True

    second = encode_heartbeat(
        node_id=bytes.fromhex(RELAY_A),
        battery_pct=81,
        battery_mv=3970,
        solar_mv=5300,
        queue_len=0,
        internet_up=True,
        timestamp=1767225900,
    )
    post_frame(client, second, relay_id=RELAY_A)
    nodes = [n for n in client.get("/api/v1/nodes").json()["nodes"] if n["id"] == RELAY_A]
    assert len(nodes) == 1 and nodes[0]["battery_pct"] == 81


def test_heartbeat_offline_node_and_json_endpoint(client):
    response = client.post(
        "/api/v1/relay/heartbeat",
        json={
            "node_id": "00beef",
            "name": "Quetta rooftop relay",
            "battery_pct": 55,
            "battery_mv": 3760,
            "solar_mv": 0,
            "queue_len": 4,
            "internet_up": False,
        },
        headers=HEADERS,
    )
    assert response.status_code == 200, response.text
    node = response.json()["node"]
    assert node["name"] == "Quetta rooftop relay"
    assert node["battery_pct"] == 55 and node["internet_up"] is False and node["queue_len"] == 4
    assert client.post("/api/v1/relay/heartbeat", json={"node_id": "00beef"}).status_code == 401


def test_cancel_frame_marks_false_alarm(client):
    alert_id = post_frame(client, make_sos()).json()["alert_id"]
    cancel = encode_cancel(msg_id=0x1234, device_id=DEVICE, reason=CancelReason.FALSE_ALARM)
    response = post_frame(client, cancel, relay_id=RELAY_B)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["type"] == "cancel" and body["cancelled"] is True
    assert body["alert"]["status"] == "false_alarm"
    detail = client.get(f"/api/v1/alerts/{alert_id}").json()
    assert detail["status"] == "false_alarm"
    assert any(e["kind"] == "cancelled" for e in detail["events"])
    # terminal state cannot be reopened
    patch = client.patch(f"/api/v1/alerts/{alert_id}", json={"status": "dispatched"})
    assert patch.status_code == 409


def test_cancel_for_unknown_alert_is_ignored(client):
    cancel = encode_cancel(msg_id=99, device_id=DEVICE, reason=CancelReason.RESOLVED)
    body = post_frame(client, cancel).json()
    assert body["cancelled"] is False and body["alert"] is None


# --------------------------------------------------------------------------- #
# Workflow
# --------------------------------------------------------------------------- #


def test_alert_workflow_transitions_and_notes(client):
    alert_id = post_frame(client, make_sos()).json()["alert_id"]

    r = client.patch(
        f"/api/v1/alerts/{alert_id}",
        json={"status": "dispatched", "note": "Rescue 1122 Quetta unit dispatched", "assigned_to": "Rescue 1122 Quetta"},
    )
    assert r.status_code == 200, r.text
    alert = r.json()
    assert alert["status"] == "dispatched"
    assert alert["assigned_to"] == "Rescue 1122 Quetta"
    assert alert["last_note"] == "Rescue 1122 Quetta unit dispatched"
    kinds = [e["kind"] for e in alert["events"]]
    assert "status_changed" in kinds and "note" in kinds and "assigned" in kinds
    assert any("New → Rescue dispatched" in e["detail"] for e in alert["events"])

    r = client.patch(f"/api/v1/alerts/{alert_id}", json={"status": "rescued", "note": "Family found safe"})
    assert r.status_code == 200 and r.json()["status"] == "rescued"
    r = client.patch(f"/api/v1/alerts/{alert_id}", json={"status": "closed"})
    assert r.status_code == 200 and r.json()["status"] == "closed"
    r = client.patch(f"/api/v1/alerts/{alert_id}", json={"status": "new"})
    assert r.status_code == 409
    assert "cannot move alert" in r.json()["detail"]

    # note-only update on closed alert still allowed
    r = client.patch(f"/api/v1/alerts/{alert_id}", json={"note": "Post-incident review filed"})
    assert r.status_code == 200
    assert r.json()["events"][-1]["kind"] == "note"


def test_update_validation(client):
    alert_id = post_frame(client, make_sos()).json()["alert_id"]
    assert client.patch(f"/api/v1/alerts/{alert_id}", json={}).status_code == 422
    assert client.patch(f"/api/v1/alerts/{alert_id}", json={"status": "bogus"}).status_code == 422
    assert client.patch("/api/v1/alerts/99999", json={"status": "acknowledged"}).status_code == 404
    assert client.get("/api/v1/alerts/99999").status_code == 404
    assert client.get("/api/v1/alerts?status=bogus").status_code == 422


def test_alert_filters(client):
    post_frame(client, make_sos(msg_id=1, need=Need.MEDICAL, timestamp=1000))
    post_frame(client, make_sos(msg_id=2, need=Need.WATER, timestamp=1001))
    post_frame(client, make_sos(msg_id=3, need=Need.VEHICLE, timestamp=1002))
    assert client.get("/api/v1/alerts").json()["count"] == 3
    assert client.get("/api/v1/alerts?need=2").json()["count"] == 1
    water = client.get("/api/v1/alerts?need=2").json()["alerts"][0]["id"]
    client.patch(f"/api/v1/alerts/{water}", json={"status": "closed"})
    assert client.get("/api/v1/alerts?active_only=true").json()["count"] == 2
    assert client.get("/api/v1/alerts?status=closed").json()["count"] == 1
    assert client.get("/api/v1/alerts?limit=1").json()["count"] == 1


def test_export_csv(client):
    post_frame(client, make_sos())
    response = client.get("/api/v1/export/alerts.csv")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/csv")
    assert "attachment" in response.headers["content-disposition"]
    rows = list(csv.DictReader(io.StringIO(response.text)))
    assert len(rows) == 1
    assert rows[0]["need_label"] == "Medical"
    assert rows[0]["text"] == "need insulin"
    assert rows[0]["priority"] == "critical"


def test_stats(client):
    assert client.get("/api/v1/stats").json()["total_alerts"] == 0
    a = post_frame(client, make_sos(msg_id=1, need=Need.MEDICAL, timestamp=1000)).json()["alert_id"]
    post_frame(client, make_sos(msg_id=2, need=Need.WATER, timestamp=1001))
    b = post_frame(client, make_sos(msg_id=3, need=Need.VEHICLE, timestamp=1002)).json()["alert_id"]
    client.patch(f"/api/v1/alerts/{a}", json={"status": "dispatched"})
    client.patch(f"/api/v1/alerts/{b}", json={"status": "rescued"})
    stats = client.get("/api/v1/stats").json()
    assert stats["total_alerts"] == 3
    assert stats["active"] == 2
    assert stats["critical_active"] == 1
    assert stats["resolved"] == 1
    assert stats["by_status"]["new"] == 1 and stats["by_status"]["dispatched"] == 1 and stats["by_status"]["rescued"] == 1
    assert stats["relays_total"] == 1 and stats["relays_online"] == 1
    assert stats["frames_received"] == 3


def test_alerts_log_written(client, settings):
    body = post_frame(client, make_sos()).json()
    client.patch(f"/api/v1/alerts/{body['alert_id']}", json={"status": "acknowledged"})
    log_path = settings.alerts_log_path
    assert log_path.exists()
    lines = log_path.read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) >= 2
    assert "alert.created" in lines[0] and "alert.updated" in lines[1]


# --------------------------------------------------------------------------- #
# MIC / PSK mode
# --------------------------------------------------------------------------- #


def test_psk_require_mic_mode(make_settings):
    settings = make_settings(psk="demo-psk-not-secret", require_mic=True)
    app = create_app(settings)
    with TestClient(app) as client:
        unsigned = make_sos()
        assert post_frame(client, unsigned).status_code == 422
        signed = make_sos(psk="demo-psk-not-secret")
        ok = post_frame(client, signed)
        assert ok.status_code == 200, ok.text
        assert ok.json()["created"] is True
        wrong = make_sos(msg_id=2, timestamp=2000, psk="wrong-key")
        assert post_frame(client, wrong).status_code == 422
        # DEMO frames must also be signed so the demo still works in PSK mode
        demo = client.post("/api/v1/demo/sos", json={"scenario": "medical"})
        assert demo.status_code == 200, demo.text


# --------------------------------------------------------------------------- #
# Demo endpoints
# --------------------------------------------------------------------------- #


def test_demo_scenarios_and_sos(client):
    scenarios = client.get("/api/v1/demo/scenarios").json()
    keys = {s["key"] for s in scenarios["scenarios"]}
    assert keys == {"medical", "water", "vehicle", "stranded"}
    assert len(scenarios["relays"]) == 5

    response = client.post("/api/v1/demo/sos", json={"scenario": "medical"})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["scenario"] == "medical" and body["created"] is True
    alert = body["alert"]
    assert alert["source"] == "simulation"
    assert alert["need_label"] == "Medical" and alert["priority"] == "critical"
    assert alert["latitude"] == pytest.approx(24.3605)
    assert alert["text"] == "Insulin finished"
    decoded = decode_any(bytes.fromhex(body["frame_hex"]))
    assert decoded["type"] == "sos" and decoded["need"] == int(Need.MEDICAL)
    assert "ack_frame" in body

    custom = client.post(
        "/api/v1/demo/sos",
        json={
            "scenario": "water",
            "need": 0,
            "text": "Custom demo text",
            "latitude": 25.5,
            "longitude": 68.5,
            "battery": 55,
            "people": 3,
            "accuracy": 9,
            "device_id": "0a0b0c",
            "relay_id": "0d0e0f",
        },
    ).json()
    a = custom["alert"]
    assert a["need_label"] == "Water" or a["need"] == 0  # need override 0 => Other help
    assert a["need"] == 0 and a["need_label"] == "Other help" and a["priority"] == "medium"
    assert a["text"] == "Custom demo text"
    assert a["latitude"] == pytest.approx(25.5) and a["longitude"] == pytest.approx(68.5)
    assert a["battery"] == 55 and a["people"] == 3 and a["accuracy_m"] == 9
    assert a["device_id"] == "0a0b0c" and a["relay_id"] == "0d0e0f" and a["source"] == "simulation"

    # text longer than 21 chars is clipped safely rather than failing
    long_text = client.post("/api/v1/demo/sos", json={"scenario": "vehicle", "text": "x" * 21}).json()
    assert long_text["alert"]["text"] == "x" * 21


def test_demo_seed_and_clear_preserves_real_alerts(client):
    real = post_frame(client, make_sos()).json()  # real alert id 1
    seed = client.post("/api/v1/demo/seed")
    assert seed.status_code == 200, seed.text
    seeded = seed.json()
    assert seeded["seeded_alerts"] == 6
    assert seeded["seeded_nodes"] == 14
    alerts = client.get("/api/v1/alerts").json()["alerts"]
    assert len(alerts) == 7
    assert sum(1 for a in alerts if a["source"] == "simulation") == 6
    nodes = client.get("/api/v1/nodes").json()["nodes"]
    assert len(nodes) == 14 + 2  # + real relay and real phone from ingest
    by_name = {n["name"]: n for n in nodes}
    assert by_name["Panjgur relay"]["online"] is False
    assert by_name["Derawar relay"]["online"] is True

    stats = client.get("/api/v1/stats").json()
    assert stats["total_alerts"] == 7
    assert stats["active"] >= 4
    assert stats["critical_active"] >= 2
    assert stats["relays_total"] == 6 and stats["relays_online"] == 5

    # Demo SOS can be added on top and then all simulation data cleared in one go
    client.post("/api/v1/demo/sos", json={"scenario": "stranded"})
    assert client.get("/api/v1/alerts").json()["count"] == 8
    cleared = client.delete("/api/v1/demo/data").json()
    assert cleared["deleted_alerts"] == 7
    remaining = client.get("/api/v1/alerts").json()
    assert remaining["count"] == 1 and remaining["alerts"][0]["id"] == real["alert_id"]
    remaining_nodes = client.get("/api/v1/nodes").json()["nodes"]
    assert {n["id"] for n in remaining_nodes} == {RELAY_A, "a1b2c3"}

    # seeding again is idempotent (does not duplicate demo rows)
    client.post("/api/v1/demo/seed")
    client.post("/api/v1/demo/seed")
    assert client.get("/api/v1/alerts").json()["count"] == 7


def test_demo_endpoints_can_be_disabled(make_settings):
    app = create_app(make_settings(enable_demo=False))
    with TestClient(app) as client:
        assert client.post("/api/v1/demo/sos", json={}).status_code == 404
        assert client.get("/api/v1/demo/scenarios").status_code == 404
        assert client.get("/api/v1/health").json()["demo_enabled"] is False


# --------------------------------------------------------------------------- #
# WebSocket
# --------------------------------------------------------------------------- #


def test_websocket_streams_live_events(client):
    with client.websocket_connect("/ws") as ws:
        hello = ws.receive_json()
        assert hello["type"] == "hello" and hello["data"]["stats"]["total_alerts"] == 0
        ws.send_text("ping")
        assert ws.receive_json()["type"] == "pong"

        response = client.post("/api/v1/demo/sos", json={"scenario": "medical"})
        assert response.status_code == 200
        event = ws.receive_json()
        assert event["type"] == "alert.created"
        alert = event["data"]
        assert alert["id"] == response.json()["alert_id"]
        assert alert["need_label"] == "Medical"

        client.patch(f"/api/v1/alerts/{alert['id']}", json={"status": "dispatched"})
        updated = ws.receive_json()
        assert updated["type"] == "alert.updated"
        assert updated["data"]["status"] == "dispatched"
        assert updated["data"]["events"][-1]["kind"] == "status_changed"
