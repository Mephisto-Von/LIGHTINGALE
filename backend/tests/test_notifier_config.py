from __future__ import annotations

import asyncio
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from backend.app.config import Settings
from backend.app.notifier import Notifier


class _WebhookHandler(BaseHTTPRequestHandler):
    received: list[dict] = []
    status: int = 200

    def do_POST(self):  # noqa: N802 (stdlib naming)
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length)
        self.__class__.received.append(json.loads(raw.decode("utf-8")))
        self.send_response(self.__class__.status)
        self.end_headers()

    def log_message(self, *args):  # silence test output
        pass


def _start_webhook_server(status: int = 200):
    _WebhookHandler.received = []
    _WebhookHandler.status = status
    server = ThreadingHTTPServer(("127.0.0.1", 0), _WebhookHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, f"http://127.0.0.1:{server.server_port}/hook"


def _settings(tmp_path: Path, webhook_url: str = "") -> Settings:
    return Settings(
        data_dir=tmp_path / "data",
        db_path=tmp_path / "data" / "test.db",
        rescue_webhook_url=webhook_url,
    )


def test_notifier_appends_log_and_posts_webhook(tmp_path):
    server, url = _start_webhook_server(200)
    try:
        settings = _settings(tmp_path, url)
        notifier = Notifier(settings)
        alert = {"id": 7, "need_label": "Medical", "text": "insulin"}

        asyncio.run(notifier.alert_created(alert))

        assert _WebhookHandler.received[-1]["event"] == "alert.created"
        assert _WebhookHandler.received[-1]["alert"] == alert
        lines = settings.alerts_log_path.read_text(encoding="utf-8").strip().splitlines()
        assert len(lines) == 1
        assert json.loads(lines[0])["event"] == "alert.created"

        # HTTP >= 400 is logged, never raised, and does not block the log append.
        _WebhookHandler.status = 500
        asyncio.run(notifier.alert_updated({**alert, "status": "dispatched"}))
        assert _WebhookHandler.received[-1]["event"] == "alert.updated"
        lines = settings.alerts_log_path.read_text(encoding="utf-8").strip().splitlines()
        assert len(lines) == 2 and json.loads(lines[1])["alert"]["status"] == "dispatched"
    finally:
        server.shutdown()
        server.server_close()


def test_notifier_swallows_unreachable_webhook(tmp_path):
    settings = _settings(tmp_path, "http://127.0.0.1:1/unreachable")
    notifier = Notifier(settings)
    asyncio.run(notifier.alert_created({"id": 1}))
    # Log is still written even though the webhook is down.
    lines = settings.alerts_log_path.read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 1 and json.loads(lines[0])["event"] == "alert.created"


def test_notifier_without_webhook_only_logs(tmp_path):
    settings = _settings(tmp_path, "")
    notifier = Notifier(settings)
    asyncio.run(notifier.alert_updated({"id": 2, "status": "closed"}))
    lines = settings.alerts_log_path.read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 1 and json.loads(lines[0])["event"] == "alert.updated"


def test_settings_from_env(monkeypatch, tmp_path):
    env = {
        "LIGHTINGALE_DATA_DIR": str(tmp_path / "envdata"),
        "LIGHTINGALE_DB": str(tmp_path / "custom.db"),
        "LIGHTINGALE_DASHBOARD_DIR": str(tmp_path / "dash"),
        "LIGHTINGALE_RELAY_TOKEN": "tok-env",
        "LIGHTINGALE_PSK": "psk-env",
        "LIGHTINGALE_REQUIRE_MIC": "yes",
        "LIGHTINGALE_ENABLE_DEMO": "off",
        "LIGHTINGALE_RESCUE_WEBHOOK_URL": "http://example.invalid/hook",
        "LIGHTINGALE_NODE_NAMES": '{"C0FFEE": "Quetta Relay"}',
        "LIGHTINGALE_RELAY_POSITIONS": '{"C0FFEE": {"lat": 30.18, "lon": 67.0}, "bad": "x"}',
        "LIGHTINGALE_ONLINE_WINDOW_SECONDS": "600",
    }
    for key, value in env.items():
        monkeypatch.setenv(key, value)

    s = Settings.from_env()
    assert s.data_dir == tmp_path / "envdata"
    assert s.db_path == tmp_path / "custom.db"
    assert s.dashboard_dir == tmp_path / "dash"
    assert s.relay_token == "tok-env"
    assert s.psk == "psk-env"
    assert s.require_mic is True
    assert s.enable_demo is False
    assert s.rescue_webhook_url == "http://example.invalid/hook"
    assert s.node_names == {"c0ffee": "Quetta Relay"}
    assert s.relay_positions == {"c0ffee": {"lat": 30.18, "lon": 67.0}}
    assert s.online_window_seconds == 600

    # Invalid JSON / wrongly typed maps are ignored, not fatal.
    monkeypatch.setenv("LIGHTINGALE_NODE_NAMES", "{not json")
    monkeypatch.setenv("LIGHTINGALE_RELAY_POSITIONS", "[1, 2, 3]")
    s2 = Settings.from_env()
    assert s2.node_names == {}
    assert s2.relay_positions == {}
