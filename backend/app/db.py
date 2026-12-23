"""SQLite persistence for LIGHTINGALE. Standard library only."""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

SCHEMA = """
CREATE TABLE IF NOT EXISTS alerts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    msg_uid TEXT NOT NULL UNIQUE,
    msg_id INTEGER NOT NULL,
    device_id TEXT NOT NULL,
    need INTEGER NOT NULL,
    priority TEXT NOT NULL,
    people INTEGER NOT NULL DEFAULT 0,
    battery INTEGER,
    latitude REAL NOT NULL,
    longitude REAL NOT NULL,
    accuracy_m INTEGER,
    text TEXT NOT NULL DEFAULT '',
    ttl_remaining INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'new',
    source TEXT NOT NULL DEFAULT 'lora',
    relay_id TEXT,
    rssi INTEGER,
    snr REAL,
    hops INTEGER NOT NULL DEFAULT 1,
    duplicates INTEGER NOT NULL DEFAULT 0,
    sent_at INTEGER NOT NULL,
    received_at TEXT NOT NULL,
    received_at_unix REAL NOT NULL,
    updated_at TEXT NOT NULL,
    assigned_to TEXT,
    last_note TEXT
);
CREATE INDEX IF NOT EXISTS idx_alerts_status ON alerts(status);
CREATE INDEX IF NOT EXISTS idx_alerts_received ON alerts(received_at_unix DESC);
CREATE INDEX IF NOT EXISTS idx_alerts_device ON alerts(device_id, msg_id);

CREATE TABLE IF NOT EXISTS alert_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    alert_id INTEGER NOT NULL REFERENCES alerts(id) ON DELETE CASCADE,
    at TEXT NOT NULL,
    kind TEXT NOT NULL,
    detail TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_events_alert ON alert_events(alert_id, id);

CREATE TABLE IF NOT EXISTS nodes (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    name TEXT NOT NULL,
    last_seen TEXT NOT NULL,
    last_seen_unix REAL NOT NULL,
    battery_pct INTEGER,
    battery_mv INTEGER,
    solar_mv INTEGER,
    queue_len INTEGER,
    internet_up INTEGER,
    rssi INTEGER,
    snr REAL,
    fw_version TEXT,
    latitude REAL,
    longitude REAL,
    meta TEXT
);

CREATE TABLE IF NOT EXISTS relay_frames (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    relay_id TEXT NOT NULL,
    frame_hex TEXT NOT NULL,
    frame_type TEXT NOT NULL,
    rssi INTEGER,
    snr REAL,
    received_at TEXT NOT NULL,
    result TEXT NOT NULL,
    alert_id INTEGER
);
CREATE INDEX IF NOT EXISTS idx_frames_received ON relay_frames(received_at);
"""


class Database:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.init_schema()

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.path, timeout=15.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def init_schema(self) -> None:
        with self.connect() as conn:
            conn.execute("PRAGMA journal_mode = WAL")
            conn.executescript(SCHEMA)
            # Lightweight migration for databases created before relay map positions existed.
            node_cols = {r["name"] for r in conn.execute("PRAGMA table_info(nodes)").fetchall()}
            if "latitude" not in node_cols:
                conn.execute("ALTER TABLE nodes ADD COLUMN latitude REAL")
            if "longitude" not in node_cols:
                conn.execute("ALTER TABLE nodes ADD COLUMN longitude REAL")

    def ping(self) -> bool:
        try:
            with self.connect() as conn:
                conn.execute("SELECT 1").fetchone()
            return True
        except sqlite3.Error:
            return False

    def reset(self) -> None:
        """Drop all data (used by tests and the demo reset button)."""
        with self.connect() as conn:
            conn.executescript(
                """
                DELETE FROM alert_events;
                DELETE FROM alerts;
                DELETE FROM nodes;
                DELETE FROM relay_frames;
                DELETE FROM sqlite_sequence WHERE name IN ('alerts', 'alert_events', 'relay_frames');
                """
            )
