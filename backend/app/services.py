"""Core alert workflow, ingest and demo logic for LIGHTINGALE."""

from __future__ import annotations

import json
import logging
import random
import secrets
import sqlite3
import time
from datetime import datetime, timedelta, timezone
from typing import Any

from lg_protocol import (
    AckStatus,
    NEED_LABELS,
    NEED_PRIORITY,
    Need,
    ProtocolError,
    clean_text,
    decode_any,
    encode_ack,
    encode_heartbeat,
    encode_sos,
    id_from_seed,
)

from .config import Settings
from .db import Database
from .notifier import Notifier
from .ws import ConnectionManager

log = logging.getLogger("lightingale.service")

ACTIVE_STATUSES: tuple[str, ...] = ("new", "acknowledged", "dispatched")
ALLOWED_TRANSITIONS: dict[str, set[str]] = {
    "new": {"new", "acknowledged", "dispatched", "rescued", "closed", "false_alarm"},
    "acknowledged": {"new", "acknowledged", "dispatched", "rescued", "closed", "false_alarm"},
    "dispatched": {"acknowledged", "dispatched", "rescued", "closed", "false_alarm"},
    "rescued": {"dispatched", "rescued", "closed"},
    "closed": {"closed"},
    "false_alarm": {"false_alarm"},
}

STATUS_LABELS: dict[str, str] = {
    "new": "New",
    "acknowledged": "Acknowledged",
    "dispatched": "Rescue dispatched",
    "rescued": "Rescued",
    "closed": "Closed",
    "false_alarm": "False alarm",
}

ALERT_SELECT = """
SELECT a.*,
       COALESCE(n.name, 'Relay ' || COALESCE(a.relay_id, '??????')) AS relay_name,
       COALESCE(d.name, 'SOS device ' || a.device_id) AS device_name
FROM alerts a
LEFT JOIN nodes n ON n.id = a.relay_id
LEFT JOIN nodes d ON d.id = a.device_id
"""


class ServiceError(Exception):
    def __init__(self, detail: str, status_code: int = 400):
        super().__init__(detail)
        self.detail = detail
        self.status_code = status_code


class NotFoundError(ServiceError):
    def __init__(self, detail: str):
        super().__init__(detail, 404)


class ConflictError(ServiceError):
    def __init__(self, detail: str):
        super().__init__(detail, 409)


class BadRequestError(ServiceError):
    def __init__(self, detail: str):
        super().__init__(detail, 422)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds")


DEMO_RELAYS: dict[str, dict[str, Any]] = {
    "nagarparkar": {
        "id": id_from_seed("lightingale-relay-nagarparkar").hex(),
        "name": "Nagarparkar relay",
        "lat": 24.36,
        "lon": 70.76,
    },
    "derawar": {
        "id": id_from_seed("lightingale-relay-derawar").hex(),
        "name": "Derawar relay",
        "lat": 28.77,
        "lon": 71.33,
    },
    "dalbandin": {
        "id": id_from_seed("lightingale-relay-dalbandin").hex(),
        "name": "Dalbandin relay",
        "lat": 28.89,
        "lon": 64.40,
    },
    "nushki": {
        "id": id_from_seed("lightingale-relay-nushki").hex(),
        "name": "Nushki relay",
        "lat": 29.55,
        "lon": 66.02,
    },
    "panjgur": {
        "id": id_from_seed("lightingale-relay-panjgur").hex(),
        "name": "Panjgur relay",
        "lat": 26.97,
        "lon": 64.10,
    },
}

DEMO_SCENARIOS: dict[str, dict[str, Any]] = {
    "medical": {
        "need": int(Need.MEDICAL),
        "text": "Insulin finished",
        "latitude": 24.3605,
        "longitude": 70.7550,
        "people": 2,
        "battery": 23,
        "accuracy": 14,
        "relay": "nagarparkar",
        "device_seed": "lightingale-demo-phone-thar",
        "rssi": -112,
        "snr": 5.5,
    },
    "water": {
        "need": int(Need.WATER),
        "text": "No water 2 days",
        "latitude": 28.7702,
        "longitude": 71.3340,
        "people": 4,
        "battery": 41,
        "accuracy": 22,
        "relay": "derawar",
        "device_seed": "lightingale-demo-phone-derawar",
        "rssi": -105,
        "snr": 8.0,
    },
    "vehicle": {
        "need": int(Need.VEHICLE),
        "text": "Truck broken down",
        "latitude": 28.8905,
        "longitude": 64.4020,
        "people": 3,
        "battery": 63,
        "accuracy": 18,
        "relay": "dalbandin",
        "device_seed": "lightingale-demo-phone-n40",
        "rssi": -118,
        "snr": 2.0,
    },
    "stranded": {
        "need": int(Need.STRANDED),
        "text": "Lost, no water",
        "latitude": 29.5520,
        "longitude": 66.0215,
        "people": 5,
        "battery": 17,
        "accuracy": 31,
        "relay": "nushki",
        "device_seed": "lightingale-demo-phone-nushki",
        "rssi": -121,
        "snr": -2.5,
    },
}


class AlertService:
    def __init__(self, db: Database, settings: Settings, hub: ConnectionManager, notifier: Notifier):
        self.db = db
        self.settings = settings
        self.hub = hub
        self.notifier = notifier

    # ------------------------------------------------------------------ #
    # Serialization helpers
    # ------------------------------------------------------------------ #

    def serialize_alert(
        self, row: sqlite3.Row, *, events: list[dict[str, Any]] | None = None, now: float | None = None
    ) -> dict[str, Any]:
        now = time.time() if now is None else now
        d = dict(row)
        alert: dict[str, Any] = {
            "id": d["id"],
            "msg_uid": d["msg_uid"],
            "msg_id": d["msg_id"],
            "device_id": d["device_id"],
            "device_name": d.get("device_name") or f"SOS device {d['device_id']}",
            "need": d["need"],
            "need_label": NEED_LABELS.get(d["need"], "Unknown"),
            "priority": d["priority"],
            "people": d["people"],
            "battery": d["battery"],
            "latitude": d["latitude"],
            "longitude": d["longitude"],
            "accuracy_m": d["accuracy_m"],
            "text": d["text"],
            "status": d["status"],
            "status_label": STATUS_LABELS.get(d["status"], d["status"]),
            "source": d["source"],
            "relay_id": d["relay_id"],
            "relay_name": d.get("relay_name"),
            "rssi": d["rssi"],
            "snr": d["snr"],
            "hops": d["hops"],
            "ttl_remaining": d["ttl_remaining"],
            "duplicates": d["duplicates"],
            "sent_at": d["sent_at"],
            "sent_at_iso": datetime.fromtimestamp(d["sent_at"], tz=timezone.utc).isoformat(timespec="seconds"),
            "received_at": d["received_at"],
            "received_at_unix": d["received_at_unix"],
            "updated_at": d["updated_at"],
            "age_seconds": max(0, int(now - d["received_at_unix"])),
            "assigned_to": d["assigned_to"],
            "last_note": d["last_note"],
        }
        if events is not None:
            alert["events"] = events
        return alert

    def serialize_node(self, row: sqlite3.Row, *, now: float | None = None) -> dict[str, Any]:
        now = time.time() if now is None else now
        d = dict(row)
        meta: Any = None
        if d.get("meta"):
            try:
                meta = json.loads(d["meta"])
            except (TypeError, json.JSONDecodeError):
                meta = None
        return {
            "id": d["id"],
            "kind": d["kind"],
            "name": d["name"],
            "online": (now - d["last_seen_unix"]) <= self.settings.online_window_seconds,
            "last_seen": d["last_seen"],
            "last_seen_unix": d["last_seen_unix"],
            "battery_pct": d["battery_pct"],
            "battery_mv": d["battery_mv"],
            "solar_mv": d["solar_mv"],
            "queue_len": d["queue_len"],
            "internet_up": None if d["internet_up"] is None else bool(d["internet_up"]),
            "rssi": d["rssi"],
            "snr": d["snr"],
            "fw_version": d["fw_version"],
            "latitude": d.get("latitude"),
            "longitude": d.get("longitude"),
            "meta": meta,
        }

    @staticmethod
    def _events(conn: sqlite3.Connection, alert_id: int) -> list[dict[str, Any]]:
        rows = conn.execute(
            "SELECT id, at, kind, detail FROM alert_events WHERE alert_id = ? ORDER BY id ASC", (alert_id,)
        ).fetchall()
        return [dict(r) for r in rows]

    def _alert_row(self, conn: sqlite3.Connection, alert_id: int) -> sqlite3.Row | None:
        return conn.execute(ALERT_SELECT + " WHERE a.id = ?", (alert_id,)).fetchone()

    # ------------------------------------------------------------------ #
    # Node bookkeeping
    # ------------------------------------------------------------------ #

    def _relay_name(self, relay_id: str) -> str:
        return self.settings.node_names.get(relay_id.lower(), f"Relay {relay_id.lower()}")

    def _relay_position(self, relay_id: str) -> tuple[float | None, float | None]:
        """Site registry for map plotting: env/config first, then built-in demo relay sites."""
        relay_id = relay_id.lower()
        pos = self.settings.relay_positions.get(relay_id)
        if pos:
            return float(pos["lat"]), float(pos["lon"])
        for relay in DEMO_RELAYS.values():
            if relay["id"] == relay_id:
                return float(relay["lat"]), float(relay["lon"])
        return None, None

    def _touch_relay(
        self,
        conn: sqlite3.Connection,
        relay_id: str,
        *,
        rssi: int | None,
        snr: float | None,
        now_iso: str,
        now_ts: float,
        demo: bool = False,
    ) -> None:
        relay_id = relay_id.lower()
        lat, lon = self._relay_position(relay_id)
        row = conn.execute("SELECT id FROM nodes WHERE id = ?", (relay_id,)).fetchone()
        if row is None:
            conn.execute(
                """INSERT INTO nodes (id, kind, name, last_seen, last_seen_unix, rssi, snr,
                                      latitude, longitude, meta)
                   VALUES (?, 'relay', ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    relay_id,
                    self._relay_name(relay_id),
                    now_iso,
                    now_ts,
                    rssi,
                    snr,
                    lat,
                    lon,
                    json.dumps({"demo": True}) if demo else None,
                ),
            )
        else:
            conn.execute(
                """UPDATE nodes SET last_seen = ?, last_seen_unix = ?, rssi = COALESCE(?, rssi),
                          snr = COALESCE(?, snr), latitude = COALESCE(latitude, ?),
                          longitude = COALESCE(longitude, ?) WHERE id = ?""",
                (now_iso, now_ts, rssi, snr, lat, lon, relay_id),
            )

    def _touch_phone(
        self,
        conn: sqlite3.Connection,
        device_id: str,
        *,
        battery: int | None,
        now_iso: str,
        now_ts: float,
        demo: bool = False,
    ) -> None:
        row = conn.execute("SELECT id FROM nodes WHERE id = ?", (device_id,)).fetchone()
        if row is None:
            conn.execute(
                """INSERT INTO nodes (id, kind, name, last_seen, last_seen_unix, battery_pct, meta)
                   VALUES (?, 'phone', ?, ?, ?, ?, ?)""",
                (
                    device_id,
                    f"SOS device {device_id}",
                    now_iso,
                    now_ts,
                    battery,
                    json.dumps({"demo": True}) if demo else None,
                ),
            )
        else:
            conn.execute(
                """UPDATE nodes SET last_seen = ?, last_seen_unix = ?, battery_pct = COALESCE(?, battery_pct)
                   WHERE id = ?""",
                (now_iso, now_ts, battery, device_id),
            )

    # ------------------------------------------------------------------ #
    # Ingest
    # ------------------------------------------------------------------ #

    def _log_frame(
        self,
        conn: sqlite3.Connection,
        relay_id: str,
        frame: bytes,
        frame_type: str,
        result: str,
        rssi: int | None,
        snr: float | None,
        alert_id: int | None = None,
    ) -> None:
        conn.execute(
            """INSERT INTO relay_frames (relay_id, frame_hex, frame_type, rssi, snr, received_at, result, alert_id)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (relay_id, frame.hex(), frame_type, rssi, snr, _iso(_utc_now()), result, alert_id),
        )

    async def ingest_frame(
        self,
        *,
        relay_id: str,
        frame: bytes,
        rssi: int = -110,
        snr: float = 0.0,
        hop_count: int = 1,
        source: str = "lora",
        broadcast: bool = True,
    ) -> dict[str, Any]:
        relay_id = relay_id.lower()
        now_dt = _utc_now()
        now_iso = _iso(now_dt)
        now_ts = now_dt.timestamp()
        try:
            decoded = decode_any(
                frame,
                psk=self.settings.psk or None,
                require_mic=self.settings.require_mic,
            )
        except ProtocolError as exc:
            with self.db.connect() as conn:
                self._log_frame(conn, relay_id, frame, "unknown", "rejected", rssi, snr)
            raise BadRequestError(f"invalid frame: {exc}") from exc

        ftype = decoded["type"]

        if ftype == "sos":
            return await self._ingest_sos(
                decoded,
                frame=frame,
                relay_id=relay_id,
                rssi=rssi,
                snr=snr,
                hop_count=hop_count,
                source=source,
                now_dt=now_dt,
                now_iso=now_iso,
                now_ts=now_ts,
                broadcast=broadcast,
            )
        if ftype == "heartbeat":
            return await self._ingest_heartbeat(decoded, frame, now_dt, broadcast=broadcast)
        if ftype == "cancel":
            return await self._ingest_cancel(decoded, frame, relay_id, now_iso, now_ts, broadcast=broadcast)

        with self.db.connect() as conn:
            self._log_frame(conn, relay_id, frame, ftype, "ignored", rssi, snr)
        return {"ok": True, "type": ftype, "ignored": True}

    async def _ingest_sos(
        self,
        decoded: dict[str, Any],
        *,
        frame: bytes,
        relay_id: str,
        rssi: int,
        snr: float,
        hop_count: int,
        source: str,
        now_dt: datetime,
        now_iso: str,
        now_ts: float,
        broadcast: bool,
    ) -> dict[str, Any]:
        device_id = decoded["device_id"]
        msg_id = int(decoded["msg_id"])
        timestamp = int(decoded["timestamp"])
        msg_uid = f"{device_id}:{msg_id}:{timestamp}"
        need = int(decoded["need"])
        priority = NEED_PRIORITY.get(need, "medium")
        people = int(decoded["people"])
        battery = decoded["battery"]
        accuracy = decoded["accuracy_m"]
        demo = source == "simulation"

        created = False
        with self.db.connect() as conn:
            existing = conn.execute("SELECT id, duplicates FROM alerts WHERE msg_uid = ?", (msg_uid,)).fetchone()
            if existing is not None:
                alert_id = int(existing["id"])
                conn.execute(
                    "UPDATE alerts SET duplicates = duplicates + 1 WHERE id = ?",
                    (alert_id,),
                )
                conn.execute(
                    "INSERT INTO alert_events (alert_id, at, kind, detail) VALUES (?, ?, 'duplicate', ?)",
                    (
                        alert_id,
                        now_iso,
                        f"Retransmission received via relay {relay_id} ({rssi} dBm, SNR {snr:.1f} dB)",
                    ),
                )
                self._log_frame(conn, relay_id, frame, "sos", "duplicate", rssi, snr, alert_id)
                self._touch_relay(
                    conn, relay_id, rssi=rssi, snr=snr, now_iso=now_iso, now_ts=now_ts, demo=demo
                )
            else:
                created = True
                cur = conn.execute(
                    """INSERT INTO alerts (
                           msg_uid, msg_id, device_id, need, priority, people, battery,
                           latitude, longitude, accuracy_m, text, ttl_remaining, status, source,
                           relay_id, rssi, snr, hops, duplicates, sent_at, received_at, received_at_unix, updated_at
                       ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'new', ?, ?, ?, ?, ?, 0, ?, ?, ?, ?)""",
                    (
                        msg_uid,
                        msg_id,
                        device_id,
                        need,
                        priority,
                        people,
                        battery,
                        decoded["latitude"],
                        decoded["longitude"],
                        accuracy,
                        decoded["text"],
                        decoded["ttl"],
                        source,
                        relay_id,
                        rssi,
                        snr,
                        hop_count,
                        timestamp,
                        now_iso,
                        now_ts,
                        now_iso,
                    ),
                )
                alert_id = int(cur.lastrowid)
                self._log_frame(conn, relay_id, frame, "sos", "accepted", rssi, snr, alert_id)
                conn.execute(
                    "INSERT INTO alert_events (alert_id, at, kind, detail) VALUES (?, ?, 'created', ?)",
                    (
                        alert_id,
                        now_iso,
                        f"SOS received by relay {relay_id} — {rssi} dBm, SNR {snr:.1f} dB, {hop_count} hop(s)",
                    ),
                )
                conn.execute(
                    "INSERT INTO alert_events (alert_id, at, kind, detail) VALUES (?, ?, 'forwarded', ?)",
                    (alert_id, now_iso, "Forwarded to LIGHTINGALE bridge and queued for Rescue 1122 dispatch"),
                )
                self._touch_relay(conn, relay_id, rssi=rssi, snr=snr, now_iso=now_iso, now_ts=now_ts, demo=demo)
                self._touch_phone(conn, device_id, battery=battery, now_iso=now_iso, now_ts=now_ts, demo=demo)

            row = self._alert_row(conn, alert_id)
            assert row is not None
            alert = self.serialize_alert(row, now=now_ts)
            events = self._events(conn, alert_id)
            counts = conn.execute(
                """SELECT (SELECT COUNT(*) FROM alerts) AS total,
                          (SELECT COUNT(*) FROM alerts WHERE status IN ('new','acknowledged','dispatched')) AS active,
                          (SELECT COUNT(*) FROM nodes WHERE kind = 'relay') AS relays"""
            ).fetchone()

        ack = encode_ack(
            msg_id=msg_id,
            device_id=bytes.fromhex(device_id),
            relay_id=bytes.fromhex(relay_id),
            status=AckStatus.DELIVERED_TO_RESCUE,
            hop_count=hop_count,
            rssi=rssi,
            snr=round(snr),
            timestamp=int(now_ts),
        )
        response: dict[str, Any] = {
            "ok": True,
            "type": "sos",
            "created": created,
            "duplicate": not created,
            "alert_id": alert_id,
            "alert": alert,
            "ack_status": int(AckStatus.DELIVERED_TO_RESCUE),
            "ack_frame": ack.hex(),
            "stats": {
                "total_alerts": counts["total"],
                "active": counts["active"],
                "relays": counts["relays"],
            },
        }

        if broadcast:
            if created:
                await self.hub.broadcast({"type": "alert.created", "data": alert})
            else:
                detail = alert | {"events": events}
                await self.hub.broadcast({"type": "alert.updated", "data": detail})
        detail = alert | {"events": events}
        if created:
            await self.notifier.alert_created(detail)
        else:
            await self.notifier.alert_updated(detail)
        return response

    async def _ingest_heartbeat(
        self, decoded: dict[str, Any], frame: bytes, now_dt: datetime, *, broadcast: bool
    ) -> dict[str, Any]:
        now_iso = _iso(now_dt)
        now_ts = now_dt.timestamp()
        node_id = decoded["node_id"]
        with self.db.connect() as conn:
            existing = conn.execute("SELECT id, kind, name FROM nodes WHERE id = ?", (node_id,)).fetchone()
            kind = existing["kind"] if existing is not None else "relay"
            name = existing["name"] if existing is not None else self._relay_name(node_id)
            values = (
                decoded["battery_pct"],
                decoded["battery_mv"],
                decoded["solar_mv"],
                decoded["queue_len"],
                1 if decoded["internet_up"] else 0,
                now_iso,
                now_ts,
            )
            if existing is None:
                conn.execute(
                    """INSERT INTO nodes (id, kind, name, last_seen, last_seen_unix, battery_pct, battery_mv,
                                          solar_mv, queue_len, internet_up)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (node_id, kind, name, now_iso, now_ts, *values[:5]),
                )
            else:
                conn.execute(
                    """UPDATE nodes SET battery_pct = ?, battery_mv = ?, solar_mv = ?, queue_len = ?,
                              internet_up = ?, last_seen = ?, last_seen_unix = ? WHERE id = ?""",
                    (*values, node_id),
                )
            self._log_frame(conn, node_id, frame, "heartbeat", "node-updated", None, None)
            row = conn.execute("SELECT * FROM nodes WHERE id = ?", (node_id,)).fetchone()
        node = self.serialize_node(row, now=now_ts)
        if broadcast:
            await self.hub.broadcast({"type": "node.updated", "data": node})
        return {"ok": True, "type": "heartbeat", "node": node}

    async def _ingest_cancel(
        self,
        decoded: dict[str, Any],
        frame: bytes,
        relay_id: str,
        now_iso: str,
        now_ts: float,
        *,
        broadcast: bool,
    ) -> dict[str, Any]:
        device_id = decoded["device_id"]
        msg_id = int(decoded["msg_id"])
        cancelled = False
        alert: dict[str, Any] | None = None
        with self.db.connect() as conn:
            row = conn.execute(
                ALERT_SELECT + " WHERE a.device_id = ? AND a.msg_id = ? ORDER BY a.id DESC LIMIT 1",
                (device_id, msg_id),
            ).fetchone()
            self._log_frame(conn, relay_id, frame, "cancel", "received", None, None, int(row["id"]) if row else None)
            if row is not None:
                alert_id = int(row["id"])
                status = row["status"]
                if (
                    status != "false_alarm"
                    and status in ALLOWED_TRANSITIONS
                    and "false_alarm" in ALLOWED_TRANSITIONS[status]
                ):
                    conn.execute(
                        "UPDATE alerts SET status = 'false_alarm', updated_at = ? WHERE id = ?",
                        (now_iso, alert_id),
                    )
                    conn.execute(
                        "INSERT INTO alert_events (alert_id, at, kind, detail) VALUES (?, ?, 'cancelled', ?)",
                        (alert_id, now_iso, f"Sender cancelled the alert (reason code {decoded['reason']})"),
                    )
                    cancelled = True
                else:
                    conn.execute(
                        "INSERT INTO alert_events (alert_id, at, kind, detail) VALUES (?, ?, 'note', ?)",
                        (
                            alert_id,
                            now_iso,
                            f"Sender sent a cancel (reason code {decoded['reason']}), but alert is already '{status}'",
                        ),
                    )
                new_row = self._alert_row(conn, alert_id)
                if new_row is not None:
                    alert = self.serialize_alert(new_row, events=self._events(conn, alert_id), now=now_ts)
        if alert is not None and broadcast:
            await self.hub.broadcast({"type": "alert.updated", "data": alert})
        if alert is not None and cancelled:
            await self.notifier.alert_updated(alert)
        return {"ok": True, "type": "cancel", "cancelled": cancelled, "alert": alert}

    # ------------------------------------------------------------------ #
    # Queries
    # ------------------------------------------------------------------ #

    def list_alerts(
        self,
        *,
        status: str | None = None,
        active_only: bool = False,
        need: int | None = None,
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if status:
            clauses.append("a.status = ?")
            params.append(status)
        if active_only:
            clauses.append("a.status IN ('new','acknowledged','dispatched')")
        if need is not None:
            clauses.append("a.need = ?")
            params.append(need)
        where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        params.append(limit)
        now = time.time()
        with self.db.connect() as conn:
            rows = conn.execute(
                ALERT_SELECT + where + " ORDER BY a.received_at_unix DESC, a.id DESC LIMIT ?", params
            ).fetchall()
        return [self.serialize_alert(r, now=now) for r in rows]

    def get_alert(self, alert_id: int) -> dict[str, Any]:
        with self.db.connect() as conn:
            row = self._alert_row(conn, alert_id)
            if row is None:
                raise NotFoundError(f"alert {alert_id} not found")
            return self.serialize_alert(row, events=self._events(conn, alert_id))

    def list_nodes(self) -> list[dict[str, Any]]:
        now = time.time()
        with self.db.connect() as conn:
            rows = conn.execute("SELECT * FROM nodes ORDER BY kind ASC, name ASC").fetchall()
        return [self.serialize_node(r, now=now) for r in rows]

    def get_stats(self) -> dict[str, Any]:
        now = time.time()
        now_dt = datetime.fromtimestamp(now, tz=timezone.utc)
        midnight = now_dt.replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
        cutoff = now - self.settings.online_window_seconds
        with self.db.connect() as conn:
            status_rows = conn.execute("SELECT status, COUNT(*) AS n FROM alerts GROUP BY status").fetchall()
            by_status = {str(r["status"]): int(r["n"]) for r in status_rows}
            priority_rows = conn.execute(
                """SELECT priority, COUNT(*) AS n FROM alerts
                   WHERE status IN ('new','acknowledged','dispatched') GROUP BY priority"""
            ).fetchall()
            by_priority = {str(r["priority"]): int(r["n"]) for r in priority_rows}
            need_rows = conn.execute("SELECT need, COUNT(*) AS n FROM alerts GROUP BY need").fetchall()
            by_need = {str(r["need"]): int(r["n"]) for r in need_rows}
            totals = conn.execute(
                """SELECT COUNT(*) AS total, COALESCE(SUM(duplicates), 0) AS duplicates,
                          COALESCE(SUM(CASE WHEN received_at_unix >= ? THEN 1 ELSE 0 END), 0) AS today
                   FROM alerts""",
                (midnight,),
            ).fetchone()
            node_row = conn.execute(
                """SELECT COUNT(*) AS total,
                          COALESCE(SUM(CASE WHEN last_seen_unix >= ? THEN 1 ELSE 0 END), 0) AS online,
                          COALESCE(SUM(CASE WHEN kind = 'relay' AND last_seen_unix >= ? THEN 1 ELSE 0 END), 0) AS relays_online,
                          COALESCE(SUM(CASE WHEN kind = 'relay' THEN 1 ELSE 0 END), 0) AS relays_total
                   FROM nodes""",
                (cutoff, cutoff),
            ).fetchone()
            frames = conn.execute("SELECT COUNT(*) AS n FROM relay_frames").fetchone()
        active = sum(by_status.get(s, 0) for s in ACTIVE_STATUSES)
        resolved = by_status.get("rescued", 0) + by_status.get("closed", 0) + by_status.get("false_alarm", 0)
        return {
            "total_alerts": int(totals["total"]),
            "today_alerts": int(totals["today"]),
            "active": active,
            "critical_active": by_priority.get("critical", 0),
            "resolved": resolved,
            "duplicates": int(totals["duplicates"]),
            "by_status": by_status,
            "by_priority": by_priority,
            "by_need": by_need,
            "nodes_total": int(node_row["total"]),
            "nodes_online": int(node_row["online"]),
            "relays_online": int(node_row["relays_online"]),
            "relays_total": int(node_row["relays_total"]),
            "frames_received": int(frames["n"]),
            "generated_at": _iso(now_dt),
        }

    # ------------------------------------------------------------------ #
    # Workflow
    # ------------------------------------------------------------------ #

    async def update_alert(
        self,
        alert_id: int,
        *,
        status: str | None = None,
        note: str | None = None,
        assigned_to: str | None = None,
    ) -> dict[str, Any]:
        if status is None and note is None and assigned_to is None:
            raise BadRequestError("provide at least one of status, note, assigned_to")
        now_dt = _utc_now()
        now_iso = _iso(now_dt)
        with self.db.connect() as conn:
            row = self._alert_row(conn, alert_id)
            if row is None:
                raise NotFoundError(f"alert {alert_id} not found")
            current = row["status"]
            changed_status = False
            if status is not None and status != current:
                if status not in ALLOWED_TRANSITIONS.get(current, set()):
                    raise ConflictError(
                        f"cannot move alert from '{current}' to '{status}'; allowed: "
                        f"{sorted(s for s in ALLOWED_TRANSITIONS.get(current, set()) if s != current)}"
                    )
                conn.execute(
                    "UPDATE alerts SET status = ?, updated_at = ? WHERE id = ?", (status, now_iso, alert_id)
                )
                detail = f"{STATUS_LABELS.get(current, current)} → {STATUS_LABELS.get(status, status)}"
                conn.execute(
                    "INSERT INTO alert_events (alert_id, at, kind, detail) VALUES (?, ?, 'status_changed', ?)",
                    (alert_id, now_iso, detail),
                )
                changed_status = True
            if note is not None and note.strip():
                clean_note = note.strip()
                conn.execute(
                    "UPDATE alerts SET last_note = ?, updated_at = ? WHERE id = ?", (clean_note, now_iso, alert_id)
                )
                conn.execute(
                    "INSERT INTO alert_events (alert_id, at, kind, detail) VALUES (?, ?, 'note', ?)",
                    (alert_id, now_iso, clean_note),
                )
            if assigned_to is not None:
                value = assigned_to.strip() or None
                conn.execute(
                    "UPDATE alerts SET assigned_to = ?, updated_at = ? WHERE id = ?", (value, now_iso, alert_id)
                )
                if value:
                    conn.execute(
                        "INSERT INTO alert_events (alert_id, at, kind, detail) VALUES (?, ?, 'assigned', ?)",
                        (alert_id, now_iso, f"Assigned to {value}"),
                    )
            new_row = self._alert_row(conn, alert_id)
            assert new_row is not None
            alert = self.serialize_alert(new_row, events=self._events(conn, alert_id))
        await self.hub.broadcast({"type": "alert.updated", "data": alert})
        if changed_status or note is not None or assigned_to is not None:
            await self.notifier.alert_updated(alert)
        return alert

    # ------------------------------------------------------------------ #
    # Demo / simulation helpers
    # ------------------------------------------------------------------ #

    async def demo_sos(self, payload: Any) -> dict[str, Any]:
        scenario_name = payload.scenario
        if scenario_name in (None, "random"):
            scenario_name = random.choice(list(DEMO_SCENARIOS))
        base = DEMO_SCENARIOS[scenario_name]
        relay = DEMO_RELAYS[base["relay"]]
        relay_id = (payload.relay_id or relay["id"]).lower()
        device_id = payload.device_id.lower() if payload.device_id else id_from_seed(base["device_seed"]).hex()
        need = base["need"] if payload.need is None else int(payload.need)
        latitude = base["latitude"] if payload.latitude is None else float(payload.latitude)
        longitude = base["longitude"] if payload.longitude is None else float(payload.longitude)
        people = base["people"] if payload.people is None else int(payload.people)
        battery = base["battery"] if payload.battery is None else int(payload.battery)
        accuracy = base["accuracy"] if payload.accuracy is None else int(payload.accuracy)
        raw_text = base["text"] if payload.text is None else payload.text
        text = clean_text(raw_text, max_bytes=21)
        msg_id = secrets.randbelow(0x10000)
        timestamp = int(time.time())
        frame = encode_sos(
            msg_id=msg_id,
            device_id=bytes.fromhex(device_id),
            need=need,
            latitude=latitude,
            longitude=longitude,
            timestamp=timestamp,
            battery=battery,
            accuracy=accuracy,
            people=people,
            text=text,
            psk=self.settings.psk or None,
        )
        response = await self.ingest_frame(
            relay_id=relay_id,
            frame=frame,
            rssi=base["rssi"],
            snr=base["snr"],
            hop_count=1,
            source="simulation",
        )
        response["scenario"] = scenario_name
        response["frame_hex"] = frame.hex()
        response["latency_ms"] = random.randint(180, 420)
        return response

    async def demo_heartbeat(self, payload: Any) -> dict[str, Any]:
        node_id = payload.node_id.lower()
        with self.db.connect() as conn:
            existing = conn.execute("SELECT name, meta FROM nodes WHERE id = ?", (node_id,)).fetchone()
            if payload.name:
                name = payload.name
            elif existing is not None:
                name = existing["name"]
            else:
                name = self._relay_name(node_id)
            is_demo_node = (
                existing is not None and existing["meta"] is not None and '"demo": true' in existing["meta"]
            )
            conn.execute(
                """INSERT INTO nodes (id, kind, name, last_seen, last_seen_unix, meta)
                   VALUES (?, 'relay', ?, ?, ?, ?)
                   ON CONFLICT(id) DO UPDATE SET name = excluded.name,
                       meta = COALESCE(nodes.meta, excluded.meta)""",
                (
                    node_id,
                    name,
                    _iso(_utc_now()),
                    time.time(),
                    json.dumps({"demo": True}) if is_demo_node or existing is None else None,
                ),
            )
        frame = encode_heartbeat(
            node_id=bytes.fromhex(node_id),
            battery_pct=payload.battery_pct if payload.battery_pct is not None else 255,
            battery_mv=payload.battery_mv,
            solar_mv=payload.solar_mv,
            queue_len=payload.queue_len,
            internet_up=payload.internet_up,
            timestamp=int(time.time()),
        )
        result = await self.ingest_frame(relay_id=node_id, frame=frame, source="simulation")
        result["name"] = name
        return result

    def _clear_demo_sync(self, conn: sqlite3.Connection) -> dict[str, int]:
        cur_alerts = conn.execute("DELETE FROM alerts WHERE source = 'simulation'")
        cur_nodes = conn.execute("DELETE FROM nodes WHERE meta LIKE '%\"demo\": true%'")
        conn.execute("DELETE FROM alert_events WHERE alert_id NOT IN (SELECT id FROM alerts)")
        return {"deleted_alerts": cur_alerts.rowcount, "deleted_nodes": cur_nodes.rowcount}

    async def clear_demo(self) -> dict[str, Any]:
        with self.db.connect() as conn:
            counts = self._clear_demo_sync(conn)
        await self.hub.broadcast({"type": "demo.cleared", "data": counts})
        return {"ok": True, **counts}

    async def seed_demo(self) -> dict[str, Any]:
        now = _utc_now()
        now_ts = now.timestamp()
        with self.db.connect() as conn:
            counts = self._clear_demo_sync(conn)

            # --- nodes --------------------------------------------------- #
            node_defs = [
                ("nagarparkar", "relay", 92, 4090, 5350, 0, 1, 15, None),
                ("derawar", "relay", 78, 3940, 5100, 0, 1, 40, None),
                ("dalbandin", "relay", 64, 3780, 4900, 1, 1, 120, None),
                ("nushki", "relay", 88, 4010, 5240, 0, 1, 55, None),
                ("panjgur", "relay", 12, 3480, 1200, 7, 0, 52 * 60, "relay-1.0.0"),
            ]
            for key, kind, pct, bmv, smv, queue, inet, ago_s, fw in node_defs:
                relay = DEMO_RELAYS[key]
                conn.execute(
                    """INSERT INTO nodes (id, kind, name, last_seen, last_seen_unix, battery_pct, battery_mv,
                                          solar_mv, queue_len, internet_up, rssi, snr, fw_version,
                                          latitude, longitude, meta)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        relay["id"],
                        kind,
                        relay["name"],
                        _iso(now - timedelta(seconds=ago_s)),
                        now_ts - ago_s,
                        pct,
                        bmv,
                        smv,
                        queue,
                        inet,
                        -108 - random.randint(0, 12),
                        round(random.uniform(1.0, 9.0), 1),
                        fw or "relay-1.0.0",
                        relay["lat"],
                        relay["lon"],
                        json.dumps({"demo": True}),
                    ),
                )

            dongle_defs = [
                ("lightingale-dongle-derawar-01", "Derawar dongle #1", 71, 3810, 5050, 25),
                ("lightingale-dongle-thar-02", "Thar dongle #2", 58, 3705, 4980, 95),
                ("lightingale-dongle-n40-03", "N-40 dongle #3", 84, 3905, 5210, 300),
            ]
            for seed, name, pct, bmv, smv, ago_s in dongle_defs:
                node_id = id_from_seed(seed).hex()
                conn.execute(
                    """INSERT INTO nodes (id, kind, name, last_seen, last_seen_unix, battery_pct, battery_mv,
                                          solar_mv, queue_len, internet_up, rssi, snr, fw_version, meta)
                       VALUES (?, 'dongle', ?, ?, ?, ?, ?, ?, 0, 0, NULL, NULL, 'dongle-1.0.0', ?)""",
                    (
                        node_id,
                        name,
                        _iso(now - timedelta(seconds=ago_s)),
                        now_ts - ago_s,
                        pct,
                        bmv,
                        smv,
                        json.dumps({"demo": True}),
                    ),
                )

            # --- alerts -------------------------------------------------- #
            seeds = [
                {
                    "relay": "nagarparkar",
                    "need": int(Need.MEDICAL),
                    "text": "Insulin finished",
                    "people": 2,
                    "battery": 23,
                    "lat": 24.3605,
                    "lon": 70.7550,
                    "acc": 14,
                    "rssi": -112,
                    "snr": 5.5,
                    "dev_seed": "demo-phone-thar-1",
                    "dev_name": "Thar herder's phone",
                    "age_s": 4 * 60,
                    "status": "new",
                    "dups": 1,
                    "tx_s": 3,
                    "events": [("created", 0, "SOS received by relay nagarparkar — -112 dBm, SNR 5.5 dB, 1 hop(s)")],
                },
                {
                    "relay": "derawar",
                    "need": int(Need.WATER),
                    "text": "No water 2 days",
                    "people": 4,
                    "battery": 41,
                    "lat": 28.7702,
                    "lon": 71.3340,
                    "acc": 22,
                    "rssi": -105,
                    "snr": 8.0,
                    "dev_seed": "demo-phone-derawar-1",
                    "dev_name": "Cholistan traveller's phone",
                    "age_s": 18 * 60,
                    "status": "dispatched",
                    "dups": 0,
                    "tx_s": 5,
                    "events": [
                        ("created", 0, "SOS received by relay derawar — -105 dBm, SNR 8.0 dB, 1 hop(s)"),
                        ("status_changed", 2 * 60, "New → Acknowledged"),
                        ("status_changed", 6 * 60, "Acknowledged → Rescue dispatched"),
                        ("note", 6 * 60, "Rescue 1122 Bahawalpur unit dispatched; ETA 55 minutes."),
                    ],
                    "assigned": "Rescue 1122 Bahawalpur",
                },
                {
                    "relay": "dalbandin",
                    "need": int(Need.VEHICLE),
                    "text": "Truck broken down",
                    "people": 3,
                    "battery": 63,
                    "lat": 28.8905,
                    "lon": 64.4020,
                    "acc": 18,
                    "rssi": -118,
                    "snr": 2.0,
                    "dev_seed": "demo-phone-n40-1",
                    "dev_name": "N-40 truck driver's phone",
                    "age_s": 47 * 60,
                    "status": "acknowledged",
                    "dups": 2,
                    "tx_s": 4,
                    "events": [
                        ("created", 0, "SOS received by relay dalbandin — -118 dBm, SNR 2.0 dB, 1 hop(s)"),
                        ("status_changed", 8 * 60, "New → Acknowledged"),
                        ("note", 8 * 60, "Volunteer relay operator contacted the driver by satellite phone."),
                    ],
                    "assigned": "Dalbandin volunteer relay",
                },
                {
                    "relay": "nushki",
                    "need": int(Need.STRANDED),
                    "text": "Lost, no water",
                    "people": 5,
                    "battery": 17,
                    "lat": 29.5520,
                    "lon": 66.0215,
                    "acc": 31,
                    "rssi": -109,
                    "snr": 6.5,
                    "dev_seed": "demo-phone-nushki-1",
                    "dev_name": "Family pickup truck phone",
                    "age_s": 2 * 3600 + 10 * 60,
                    "status": "rescued",
                    "dups": 2,
                    "tx_s": 6,
                    "events": [
                        ("created", 0, "SOS received by relay nushki — -109 dBm, SNR 6.5 dB, 1 hop(s)"),
                        ("status_changed", 4 * 60, "New → Acknowledged"),
                        ("status_changed", 9 * 60, "Acknowledged → Rescue dispatched"),
                        ("note", 9 * 60, "Levies patrol team dispatched from Nushki."),
                        ("status_changed", 58 * 60, "Rescue dispatched → Rescued"),
                        ("note", 58 * 60, "Patrol team located the family; all five safe."),
                    ],
                    "assigned": "Nushki Levies patrol",
                },
                {
                    "relay": "panjgur",
                    "need": int(Need.FOOD),
                    "text": "Food finished",
                    "people": 6,
                    "battery": 33,
                    "lat": 26.9710,
                    "lon": 64.1010,
                    "acc": 27,
                    "rssi": -121,
                    "snr": -2.5,
                    "dev_seed": "demo-phone-panjgur-1",
                    "dev_name": "Panjgur shepherd's phone",
                    "age_s": 25 * 60,
                    "status": "new",
                    "dups": 0,
                    "tx_s": 4,
                    "events": [("created", 0, "SOS received by relay panjgur — -121 dBm, SNR -2.5 dB, 2 hop(s)")],
                },
                {
                    "relay": "nagarparkar",
                    "need": int(Need.FIRE),
                    "text": "Smoke in camp",
                    "people": 4,
                    "battery": 52,
                    "lat": 24.7450,
                    "lon": 70.1800,
                    "acc": 19,
                    "rssi": -116,
                    "snr": 3.0,
                    "dev_seed": "demo-phone-islamkot-1",
                    "dev_name": "Islamkot camp phone",
                    "age_s": 70 * 60,
                    "status": "acknowledged",
                    "dups": 1,
                    "tx_s": 3,
                    "events": [
                        ("created", 0, "SOS received by relay nagarparkar — -116 dBm, SNR 3.0 dB, 2 hop(s)"),
                        ("status_changed", 5 * 60, "New → Acknowledged"),
                        ("note", 5 * 60, "Cattle fodder fire reported near camp; local volunteers responding."),
                    ],
                    "assigned": "Islamkot volunteers",
                },
            ]

            for s in seeds:
                relay = DEMO_RELAYS[s["relay"]]
                device_id = id_from_seed(s["dev_seed"]).hex()
                msg_id = 0x1000 + random.randint(0, 0x0FFF)
                received_ts = now_ts - s["age_s"]
                received_dt = now - timedelta(seconds=s["age_s"])
                sent_at = int(received_ts) - s["tx_s"]
                msg_uid = f"{device_id}:{msg_id}:{sent_at}"
                cur = conn.execute(
                    """INSERT INTO alerts (
                           msg_uid, msg_id, device_id, need, priority, people, battery, latitude, longitude,
                           accuracy_m, text, ttl_remaining, status, source, relay_id, rssi, snr, hops, duplicates,
                           sent_at, received_at, received_at_unix, updated_at, assigned_to
                       ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'simulation', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        msg_uid,
                        msg_id,
                        device_id,
                        s["need"],
                        NEED_PRIORITY[s["need"]],
                        s["people"],
                        s["battery"],
                        s["lat"],
                        s["lon"],
                        s["acc"],
                        s["text"],
                        4 if s["dups"] == 0 else 3,
                        s["status"],
                        relay["id"],
                        s["rssi"],
                        s["snr"],
                        1 if s["relay"] != "panjgur" else 2,
                        s["dups"],
                        sent_at,
                        _iso(received_dt),
                        received_ts,
                        _iso(now),
                        s.get("assigned"),
                    ),
                )
                alert_id = int(cur.lastrowid)
                last_at = _iso(received_dt)
                for kind, offset_s, detail in s["events"]:
                    at = _iso(received_dt + timedelta(seconds=offset_s))
                    last_at = at
                    conn.execute(
                        "INSERT INTO alert_events (alert_id, at, kind, detail) VALUES (?, ?, ?, ?)",
                        (alert_id, at, kind, detail),
                    )
                if s["dups"]:
                    conn.execute(
                        """INSERT INTO alert_events (alert_id, at, kind, detail) VALUES (?, ?, 'duplicate', ?)""",
                        (
                            alert_id,
                            _iso(received_dt + timedelta(seconds=12)),
                            f"Retransmission received via relay {s['relay']} ({s['rssi']} dBm, SNR {s['snr']:.1f} dB)",
                        ),
                    )
                conn.execute(
                    "UPDATE alerts SET updated_at = ? WHERE id = ?",
                    (last_at, alert_id),
                )
                conn.execute(
                    """INSERT INTO nodes (id, kind, name, last_seen, last_seen_unix, battery_pct, meta)
                       VALUES (?, 'phone', ?, ?, ?, ?, ?)
                       ON CONFLICT(id) DO UPDATE SET name = excluded.name, last_seen = excluded.last_seen,
                           last_seen_unix = excluded.last_seen_unix, battery_pct = excluded.battery_pct""",
                    (
                        device_id,
                        s["dev_name"],
                        _iso(now - timedelta(seconds=s["tx_s"])),
                        now_ts - s["tx_s"],
                        s["battery"],
                        json.dumps({"demo": True}),
                    ),
                )

        stats = self.get_stats()
        await self.hub.broadcast({"type": "demo.seeded", "data": stats})
        return {
            "ok": True,
            "cleared": counts,
            "seeded_alerts": len(seeds),
            "seeded_nodes": len(node_defs) + len(dongle_defs) + len(seeds),
            "stats": stats,
        }
