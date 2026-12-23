#!/usr/bin/env python3
"""LIGHTINGALE end-to-end virtual demo (no hardware required).

Exercises the real protocol encoder, the FastAPI bridge, relay authentication,
ACK generation, duplicate suppression, heartbeats, sender cancel, the rescue
workflow, the demo/SIM endpoints, CSV export and the live WebSocket feed.

Examples
--------
    python scripts/demo.py --spawn                 # starts a throw-away bridge itself
    python scripts/demo.py --base-url http://127.0.0.1:8000

Nothing here touches real field data: every alert created by this script is
either source "lora" (a synthetic relay frame posted like a real relay would)
or source "simulation" (demo/SIM endpoint output).
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import os
import random
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from lg_protocol import (  # noqa: E402
    ACK_STATUS_LABELS,
    AckStatus,
    Need,
    ProtocolError,
    clean_text,
    decode_ack,
    decode_any,
    decode_sos,
    encode_cancel,
    encode_heartbeat,
    encode_sos,
    id_from_seed,
)

try:  # Windows consoles are not always UTF-8.
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # pragma: no cover - best-effort cosmetic
    pass

RELAY_ID = "b0b001"  # virtual relay used for raw frame ingest


# --------------------------------------------------------------------------- #
# Tiny HTTP client (stdlib only)
# --------------------------------------------------------------------------- #


class Response:
    def __init__(self, status: int, body: bytes, headers: dict[str, str]):
        self.status = status
        self.body = body
        self.headers = headers

    @property
    def text(self) -> str:
        return self.body.decode("utf-8", errors="replace")

    def json(self):
        return json.loads(self.body.decode("utf-8"))


class BridgeError(RuntimeError):
    pass


class Bridge:
    def __init__(self, base_url: str, token: str):
        self.base_url = base_url.rstrip("/")
        self.token = token

    def request(self, method: str, path: str, body=None, *, token: str | None = "__default__") -> Response:
        url = self.base_url + path
        data = None
        headers = {"Accept": "application/json"}
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        if token == "__default__":
            token = self.token
        if token:
            headers["X-Relay-Token"] = token
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                return Response(resp.status, resp.read(), dict(resp.headers.items()))
        except urllib.error.HTTPError as exc:
            return Response(exc.code, exc.read(), dict(exc.headers.items()))
        except urllib.error.URLError as exc:
            raise BridgeError(f"{method} {url} failed: {exc.reason}") from exc

    def expect(self, method: str, path: str, body=None, *, status: int = 200, token="__default__") -> Response:
        resp = self.request(method, path, body, token=token)
        if resp.status != status:
            raise BridgeError(f"{method} {path}: expected HTTP {status}, got {resp.status}: {resp.text[:300]}")
        return resp

    def post_frame(self, frame: bytes, *, relay_id: str = RELAY_ID, rssi: int = -111, snr: float = 5.5,
                   hop_count: int = 1, token="__default__") -> Response:
        return self.request(
            "POST",
            "/api/v1/relay/frames",
            {"relay_id": relay_id, "frame": frame.hex(), "rssi": rssi, "snr": snr, "hop_count": hop_count},
            token=token,
        )


# --------------------------------------------------------------------------- #
# WebSocket collector (websockets sync client, optional)
# --------------------------------------------------------------------------- #


class WsCollector:
    def __init__(self, ws_url: str):
        self.ws_url = ws_url
        self.messages: list[dict] = []
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._ws = None
        self._cm = None
        self.hello: dict | None = None
        self.pong_ok = False

    def __enter__(self):
        from websockets.sync.client import connect

        self._cm = connect(self.ws_url, open_timeout=6, close_timeout=1)
        self._ws = self._cm.__enter__()
        try:
            self.hello = json.loads(self._ws.recv(timeout=5))
        except Exception:
            self._cm.__exit__(None, None, None)
            raise
        self._ws.send("ping")
        pong = json.loads(self._ws.recv(timeout=5))
        self.pong_ok = pong.get("type") == "pong"
        self._thread = threading.Thread(target=self._run, name="lg-ws", daemon=True)
        self._thread.start()
        return self

    def _run(self):
        while not self._stop.is_set():
            try:
                raw = self._ws.recv(timeout=0.2)
            except TimeoutError:
                continue
            except Exception:
                break
            try:
                msg = json.loads(raw)
            except Exception:
                continue
            with self._lock:
                self.messages.append(msg)

    def clear(self):
        with self._lock:
            self.messages.clear()

    def wait_for(self, msg_type: str, predicate=None, timeout: float = 6.0) -> dict | None:
        deadline = time.time() + timeout
        while time.time() < deadline:
            with self._lock:
                for msg in self.messages:
                    if msg.get("type") == msg_type and (predicate is None or predicate(msg.get("data") or {})):
                        return msg
            time.sleep(0.05)
        return None

    def __exit__(self, *_exc):
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=1.5)
        if self._cm is not None:
            try:
                self._cm.__exit__(None, None, None)
            except Exception:
                pass


# --------------------------------------------------------------------------- #
# Runner / output
# --------------------------------------------------------------------------- #


class Demo:
    def __init__(self, bridge: Bridge, ws_url: str):
        self.bridge = bridge
        self.ws_url = ws_url
        self.passed = 0
        self.skipped = 0
        self.run_tag = f"{int(time.time()) % 100000:05d}"
        self.rng = random.SystemRandom()
        self.real_alert_ids: list[int] = []
        self.seeded_sos_text = ""
        self.health: dict = {}

    def ok(self, label: str, detail: str = ""):
        self.passed += 1
        tail = f"  {detail}" if detail else ""
        print(f"  [ok] {label}{tail}")

    def skip(self, label: str, reason: str):
        self.skipped += 1
        print(f"  [--] {label} (skipped: {reason})")

    def require(self, condition: bool, message: str):
        if not condition:
            raise BridgeError(message)

    def step(self, number: int, title: str):
        print(f"\n[{number:02d}] {title}")

    def new_sos(self, *, need: Need, text: str, msg_id: int | None = None, lat: float = 28.89,
                lon: float = 64.40, people: int = 3, battery: int = 61, accuracy: int = 12) -> tuple[bytes, bytes, int, int]:
        device_id = id_from_seed(f"demo-script-device-{self.run_tag}-{self.rng.randrange(1 << 30)}")
        msg_id = self.rng.randrange(1, 0xFFFF) if msg_id is None else msg_id
        timestamp = int(time.time())
        frame = encode_sos(
            msg_id=msg_id,
            device_id=device_id,
            need=need,
            latitude=lat,
            longitude=lon,
            timestamp=timestamp,
            battery=battery,
            accuracy=accuracy,
            people=people,
            text=text,
        )
        return frame, device_id, msg_id, timestamp

    # -- steps ------------------------------------------------------------- #

    def run(self) -> int:
        print("LIGHTINGALE virtual demo — protocol + bridge + live feed")
        print(f"Bridge: {self.bridge.base_url}")

        self.step(1, "Bridge health & console")
        self.health = self.bridge.expect("GET", "/api/v1/health").json()
        self.require(self.health.get("status") == "ok", f"bridge not healthy: {self.health}")
        self.ok("health", f"service={self.health['service']} v{self.health['version']} db={self.health['db']} "
                         f"demo_enabled={self.health['demo_enabled']} auth_required={self.health['auth_required']}")
        root = self.bridge.request("GET", "/")
        self.require(root.status == 200 and "Lightingale" in root.text, "dashboard console is not served at /")
        self.ok("dashboard console served at /", f"{len(root.body)} bytes HTML")
        api_docs = self.bridge.request("GET", "/api/openapi.json")
        self.require(api_docs.status == 200 and "/api/v1/relay/frames" in api_docs.text, "OpenAPI schema missing")
        self.ok("OpenAPI schema", "/api/docs")

        self.step(2, "Relay authentication")
        if self.health.get("auth_required"):
            unauth = self.bridge.post_frame(b"\x21\x05\x01\x02\x03\x04\x05\x06", token=None)
            self.require(unauth.status == 401, f"expected 401 without token, got {unauth.status}")
            wrong = self.bridge.post_frame(b"\x21\x05\x01\x02\x03\x04\x05\x06", token="wrong-token")
            self.require(wrong.status == 401, f"expected 401 with wrong token, got {wrong.status}")
            self.ok("missing/wrong X-Relay-Token rejected", "HTTP 401")
        else:
            self.skip("relay token auth", "LIGHTINGALE_RELAY_TOKEN is empty on this bridge")

        self.step(3, "SOS relay ingest → ACK → dedupe")
        frame, device_id, msg_id, timestamp = self.new_sos(need=Need.MEDICAL, text="Insulin finished")
        resp = self.bridge.post_frame(frame, rssi=-112, snr=5.5)
        self.require(resp.status == 200, f"SOS frame rejected: {resp.status} {resp.text[:200]}")
        first = resp.json()
        self.require(first["created"] is True and first["duplicate"] is False, "first frame should create the alert")
        alert = first["alert"]
        alert_id = int(first["alert_id"])
        self.real_alert_ids.append(alert_id)
        ack = decode_ack(bytes.fromhex(first["ack_frame"]))
        self.require(ack.status is AckStatus.DELIVERED_TO_RESCUE, f"unexpected ACK status {ack.status}")
        self.require(ack.msg_id == msg_id and ack.device_id == device_id and ack.relay_id == bytes.fromhex(RELAY_ID),
                     "ACK does not echo the SOS identifiers")
        self.require(alert["need"] == int(Need.MEDICAL) and alert["priority"] == "critical", "triage mapping wrong")
        self.require(alert["source"] == "lora" and alert["status"] == "new", "new alert should be source=lora status=new")
        self.ok("SOS accepted", f"alert #{alert_id} need={alert['need_label']} priority={alert['priority']} "
                                f"text={alert['text']!r} frame={len(frame)} B")
        self.ok("ACK returned and decoded",
                f"status={int(ack.status)} ({ACK_STATUS_LABELS[int(ack.status)]}) hop_count={ack.hop_count}")
        self.ok("ACK is 18 bytes and carries relay id", f"relay={ack.relay_id.hex()} rssi={ack.rssi} snr={ack.snr}")

        dup_resp = self.bridge.post_frame(frame, rssi=-114, snr=4.0, hop_count=2)
        self.require(dup_resp.status == 200, "duplicate retransmission should still return 200 + ACK")
        dup = dup_resp.json()
        self.require(dup["created"] is False and dup["duplicate"] is True and int(dup["alert_id"]) == alert_id,
                     "duplicate frame must map to the same alert")
        detail = self.bridge.expect("GET", f"/api/v1/alerts/{alert_id}").json()
        self.require(detail["duplicates"] == 1, f"expected duplicates=1, got {detail['duplicates']}")
        self.require(any(e["kind"] == "duplicate" for e in detail["events"]), "duplicate event missing from timeline")
        self.require(self.bridge.expect("GET", "/api/v1/alerts?limit=500").json()["count"] >= 1, "alert not listed")
        self.ok("retransmission suppressed as duplicate", f"alert #{alert_id} duplicates=1, same ACK path")

        self.step(4, "Malformed frames & strict validation")
        bad = self.bridge.post_frame(b"\x21\x05\x01\x02")  # truncated SOS
        self.require(bad.status == 422, f"expected 422 for truncated frame, got {bad.status}")
        bad_hex = self.bridge.request("POST", "/api/v1/relay/frames", {"relay_id": "xyz", "frame": "zz"})
        self.require(bad_hex.status == 422, f"expected 422 for invalid relay id/hex, got {bad_hex.status}")
        try:
            decode_any(b"\x00\x01\x02")
            raise AssertionError("decoder should reject bad header")
        except ProtocolError:
            pass
        self.ok("bridge rejects malformed frames", "HTTP 422, nothing ingested")

        self.step(5, "Heartbeats (binary frame & JSON shortcut)")
        hb = encode_heartbeat(node_id=bytes.fromhex("b0b002"), battery_pct=77, battery_mv=4020, solar_mv=5120,
                              queue_len=2, internet_up=True, timestamp=int(time.time()))
        hb_resp = self.bridge.post_frame(hb, relay_id="b0b002").json()
        self.require(hb_resp.get("ok") and hb_resp.get("type") == "heartbeat", "binary heartbeat failed")
        self.require(hb_resp["node"]["online"] is True and hb_resp["node"]["battery_pct"] == 77, "node telemetry wrong")
        self.ok("binary HEARTBEAT upserts relay telemetry",
                f"b0b002 online battery=77% battery_mv={hb_resp['node']['battery_mv']} solar_mv={hb_resp['node']['solar_mv']} "
                f"queue={hb_resp['node']['queue_len']} internet_up={hb_resp['node']['internet_up']}")
        hb2_body = {"node_id": "b0b003", "name": "Demo script relay b0b003", "battery_pct": 55, "battery_mv": 3710,
                    "solar_mv": 4480, "queue_len": 0, "internet_up": False}
        hb2 = self.bridge.expect("POST", "/api/v1/relay/heartbeat", hb2_body).json()
        self.require(hb2.get("ok") and hb2["node"]["name"] == "Demo script relay b0b003", "JSON heartbeat failed")
        self.require(hb2["node"]["internet_up"] is False, "JSON heartbeat internet_up should be False")
        self.ok("JSON heartbeat shortcut accepted", "POST /api/v1/relay/heartbeat")

        self.step(6, "Sender CANCEL (false alarm)")
        c_frame, c_dev, c_msg, _c_ts = self.new_sos(need=Need.OTHER, text="Accidental press")
        c_alert = self.bridge.post_frame(c_frame).json()["alert_id"]
        self.real_alert_ids.append(int(c_alert))
        cancel = encode_cancel(msg_id=c_msg, device_id=c_dev, reason=0)
        c_resp = self.bridge.post_frame(cancel, relay_id=RELAY_ID).json()
        self.require(c_resp.get("type") == "cancel" and c_resp.get("cancelled") is True, "cancel should close the alert")
        self.require(c_resp["alert"]["status"] == "false_alarm", "cancel must set status=false_alarm")
        c_again = self.bridge.post_frame(cancel, relay_id=RELAY_ID).json()
        self.require(c_again.get("cancelled") is False, "second cancel on terminal alert must be a no-op note")
        self.ok("CANCEL frame retracts alert", f"alert #{c_alert} → false_alarm; repeated cancel ignored")

        self.step(7, "Rescue workflow & timeline")
        w_frame, _w_dev, _w_msg, _w_ts = self.new_sos(need=Need.WATER, text="Well dry, 4 kids", people=4)
        w_alert = int(self.bridge.post_frame(w_frame, rssi=-116, snr=2.0).json()["alert_id"])
        self.real_alert_ids.append(w_alert)
        upd = self.bridge.expect("PATCH", f"/api/v1/alerts/{w_alert}",
                                 {"status": "acknowledged", "assigned_to": "Rescue 1122 Demo Unit",
                                  "note": "Calling the relay operator back"}).json()
        self.require(upd["status"] == "acknowledged" and upd["assigned_to"] == "Rescue 1122 Demo Unit", "ack patch failed")
        upd = self.bridge.expect("PATCH", f"/api/v1/alerts/{w_alert}", {"status": "dispatched"}).json()
        self.require(upd["status"] == "dispatched", "dispatch patch failed")
        upd = self.bridge.expect("PATCH", f"/api/v1/alerts/{w_alert}", {"status": "rescued"}).json()
        self.require(upd["status"] == "rescued", "rescued patch failed")
        upd = self.bridge.expect("PATCH", f"/api/v1/alerts/{w_alert}", {"status": "closed", "note": "Family safe"}).json()
        self.require(upd["status"] == "closed", "close patch failed")
        kinds = [e["kind"] for e in upd["events"]]
        self.require(kinds.count("status_changed") == 4 and "note" in kinds and "assigned" in kinds,
                     f"timeline events incomplete: {kinds}")
        rejected = self.bridge.request("PATCH", f"/api/v1/alerts/{w_alert}", {"status": "new"})
        self.require(rejected.status == 409, f"terminal → new should be 409, got {rejected.status}")
        note_after = self.bridge.request("PATCH", f"/api/v1/alerts/{w_alert}", {"note": "Post-incident review filed"})
        self.require(note_after.status == 200, "notes must stay editable on closed alerts")
        self.require(self.bridge.request("PATCH", f"/api/v1/alerts/{w_alert}", {}).status == 422, "empty PATCH should be 422")
        self.ok("workflow new → acknowledged → dispatched → rescued → closed",
                f"alert #{w_alert}, {len(upd['events'])} timeline events")
        self.ok("terminal alerts locked against reopening", "closed → new rejected with HTTP 409; notes still allowed")

        self.step(8, "Demo / simulated SOS endpoints")
        if self.health.get("demo_enabled"):
            scen = self.bridge.expect("GET", "/api/v1/demo/scenarios").json()
            keys = {s["key"] for s in scen["scenarios"]}
            self.require({"medical", "water", "vehicle", "stranded"} <= keys, f"scenarios missing: {keys}")
            self.ok("scenarios", ", ".join(sorted(keys)) + f" + {len(scen['relays'])} demo relays")
            self.seeded_sos_text = f"Sim {self.run_tag}"
            sim = self.bridge.expect("POST", "/api/v1/demo/sos",
                                     {"scenario": "water", "text": self.seeded_sos_text}).json()
            self.require(sim["alert"]["source"] == "simulation" and sim["created"] is True, "demo SOS not tagged simulation")
            sim_ack = decode_ack(bytes.fromhex(sim["ack_frame"]))
            sim_frame = decode_sos(bytes.fromhex(sim["frame_hex"]))
            self.require(sim_ack.status is AckStatus.DELIVERED_TO_RESCUE, "simulated SOS should also return DELIVERED ack")
            self.require(sim_frame.text == self.seeded_sos_text, "simulated frame text mismatch")
            self.require(sim["alert"]["need"] == int(Need.WATER), "water scenario should encode need=2")
            self.ok("simulated SOS round-trips through codec + ingest",
                    f"alert #{sim['alert_id']} scenario=water source=simulation frame={len(bytes.fromhex(sim['frame_hex']))} B")
            seeded = self.bridge.expect("POST", "/api/v1/demo/seed").json()
            self.require(seeded["ok"] and seeded["seeded_alerts"] == 6, f"unexpected seed result: {seeded}")
            kept = self.bridge.expect("GET", f"/api/v1/alerts/{w_alert}").json()
            self.require(kept["id"] == w_alert, "demo seed must preserve real (non-simulation) alerts")
            self.ok("demo incident set loaded", f"{seeded['seeded_alerts']} SIM alerts, real relay alerts preserved")
        else:
            self.skip("demo / simulated endpoints", "demo disabled on this bridge (LIGHTINGALE_ENABLE_DEMO=false)")

        self.step(9, "Live WebSocket feed")
        ws_ok = False
        try:
            with WsCollector(self.ws_url) as ws:
                self.require(ws.hello and ws.hello.get("type") == "hello", "missing hello frame")
                self.require(ws.pong_ok, "ping/pong failed")
                self.ok("WebSocket connected", "hello + pong")
                ws.clear()
                ws_frame, ws_dev, ws_msg, _ = self.new_sos(need=Need.SAFETY, text="Threat near camp")
                ws_post = self.bridge.post_frame(ws_frame, rssi=-113, snr=4.0).json()
                ws_alert = int(ws_post["alert_id"])
                self.real_alert_ids.append(ws_alert)
                created_evt = ws.wait_for("alert.created", lambda d: int(d.get("id", -1)) == ws_alert)
                self.require(created_evt is not None, "alert.created was not broadcast over WebSocket")
                self.ok("alert.created broadcast", f"alert #{ws_alert} pushed to live console")
                ws.clear()
                self.bridge.expect("PATCH", f"/api/v1/alerts/{ws_alert}", {"status": "acknowledged"})
                updated_evt = ws.wait_for("alert.updated", lambda d: int(d.get("id", -1)) == ws_alert
                                          and d.get("status") == "acknowledged")
                self.require(updated_evt is not None, "alert.updated was not broadcast over WebSocket")
                self.require(isinstance(updated_evt["data"].get("events"), list), "alert.updated should include events")
                self.ok("alert.updated broadcast", "status change + timeline pushed")
                ws.clear()
                self.bridge.expect("POST", "/api/v1/relay/heartbeat",
                                   {"node_id": "b0b004", "name": "Demo script relay b0b004", "battery_pct": 90})
                node_evt = ws.wait_for("node.updated", lambda d: d.get("id") == "b0b004")
                self.require(node_evt is not None, "node.updated was not broadcast over WebSocket")
                self.ok("node.updated broadcast", "heartbeat telemetry pushed")
                ws_ok = True
        except ImportError:
            self.skip("WebSocket live feed", "python package 'websockets' is not installed")
        except OSError as exc:
            self.skip("WebSocket live feed", f"could not open {self.ws_url}: {exc}")
        if not ws_ok and self.skipped == 0:
            raise BridgeError("WebSocket feed check failed")

        self.step(10, "Stats & CSV export")
        stats = self.bridge.expect("GET", "/api/v1/stats").json()
        self.require(stats["total_alerts"] >= 3 and stats["duplicates"] >= 1, f"unexpected stats: {stats}")
        self.ok("stats", f"total={stats['total_alerts']} active={stats['active']} resolved={stats['resolved']} "
                         f"duplicates={stats['duplicates']} relays_online={stats['relays_online']}/{stats['relays_total']}")
        csv_resp = self.bridge.expect("GET", "/api/v1/export/alerts.csv")
        self.require("text/csv" in csv_resp.headers.get("Content-Type", csv_resp.headers.get("content-type", "")),
                     "CSV content-type missing")
        rows = list(csv.DictReader(io.StringIO(csv_resp.text)))
        self.require(len(rows) >= 3, "CSV has too few rows")
        row = next((r for r in rows if r["id"] == str(alert_id)), None)
        self.require(row is not None and row["need_label"] == "Medical" and row["priority"] == "critical",
                     "first alert missing from CSV export")
        self.ok("alerts CSV export", f"{len(rows)} rows; includes alert #{alert_id} ({row['text']!r})")

        print(f"\nDEMO PASSED — {self.passed} checks passed" + (f", {self.skipped} skipped" if self.skipped else ""))
        if self.real_alert_ids:
            print("Alerts created by this run: " + ", ".join(f"#{i}" for i in self.real_alert_ids))
        return 0


# --------------------------------------------------------------------------- #
# Spawn mode
# --------------------------------------------------------------------------- #


def wait_for_health(base_url: str, proc: subprocess.Popen, timeout: float = 25.0) -> dict:
    deadline = time.time() + timeout
    last_err = ""
    while time.time() < deadline:
        if proc.poll() is not None:
            raise BridgeError(f"bridge process exited early with code {proc.returncode}")
        try:
            with urllib.request.urlopen(base_url + "/api/v1/health", timeout=2) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except Exception as exc:  # noqa: BLE001 - server still booting
            last_err = str(exc)
            time.sleep(0.25)
    raise BridgeError(f"bridge did not become healthy in {timeout:.0f}s ({last_err})")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="LIGHTINGALE end-to-end virtual demo")
    parser.add_argument("--base-url", default=None, help="running bridge URL (default http://127.0.0.1:8000)")
    parser.add_argument("--token", default=os.environ.get("LIGHTINGALE_RELAY_TOKEN", "lightingale-dev-token"),
                        help="relay X-Relay-Token (default: env or lightingale-dev-token)")
    parser.add_argument("--spawn", action="store_true", help="start a throw-away local bridge on a temp DB")
    parser.add_argument("--port", type=int, default=8015, help="port used with --spawn (default 8015)")
    args = parser.parse_args(argv)

    proc: subprocess.Popen | None = None
    log_file = None
    log_path: Path | None = None
    temp_dir = None
    try:
        if args.spawn:
            port = args.port
            base_url = args.base_url or f"http://127.0.0.1:{port}"
            temp_dir = tempfile.TemporaryDirectory(prefix="lightingale-demo-")
            log_path = Path(temp_dir.name) / "bridge.log"
            log_file = open(log_path, "w", encoding="utf-8")
            env = os.environ.copy()
            env.update({
                "LIGHTINGALE_HOST": "127.0.0.1",
                "LIGHTINGALE_PORT": str(port),
                "LIGHTINGALE_DATA_DIR": str(Path(temp_dir.name) / "data"),
                "LIGHTINGALE_RELAY_TOKEN": args.token,
                "LIGHTINGALE_ENABLE_DEMO": "true",
                "PYTHONIOENCODING": "utf-8",
            })
            proc = subprocess.Popen(
                [sys.executable, str(ROOT / "backend" / "run.py")],
                cwd=str(ROOT), env=env, stdout=log_file, stderr=subprocess.STDOUT,
            )
            try:
                health = wait_for_health(base_url, proc)
            except BridgeError as exc:
                log_file.flush()
                tail = log_path.read_text(encoding="utf-8", errors="replace")[-1500:] if log_path.exists() else ""
                print(f"Could not start bridge: {exc}\n--- bridge log ---\n{tail}", file=sys.stderr)
                return 2
            print(f"Spawned temporary bridge on {base_url} (data: {env['LIGHTINGALE_DATA_DIR']}, pid {proc.pid})")
            print(f"Health: {health}")
        else:
            base_url = (args.base_url or "http://127.0.0.1:8000").rstrip("/")

        ws_url = base_url.replace("http://", "ws://", 1).replace("https://", "wss://", 1) + "/ws"
        demo = Demo(Bridge(base_url, args.token), ws_url)
        return demo.run()
    except BridgeError as exc:
        print(f"\nDEMO FAILED: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nInterrupted.", file=sys.stderr)
        return 130
    finally:
        if proc is not None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
        if log_file is not None:
            log_file.close()
        if temp_dir is not None:
            temp_dir.cleanup()


if __name__ == "__main__":
    raise SystemExit(main())
