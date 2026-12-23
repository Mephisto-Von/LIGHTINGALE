"""Outbound notifications for new/updated alerts.

Always appends a JSON line to ``<data_dir>/alerts.log``. If
``LIGHTINGALE_RESCUE_WEBHOOK_URL`` is configured, the same payload is POSTed to
that endpoint (the hook where a Rescue 1122 / volunteer dispatch integration
would plug in). Network failures are logged and never block ingest.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from typing import Any

import httpx

from .config import Settings

log = logging.getLogger("lightingale.notifier")


class Notifier:
    def __init__(self, settings: Settings):
        self.settings = settings

    def _append_log(self, record: dict[str, Any]) -> None:
        line = json.dumps(record, ensure_ascii=False)
        with open(self.settings.alerts_log_path, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")

    async def _post_webhook(self, record: dict[str, Any]) -> None:
        url = self.settings.rescue_webhook_url
        if not url:
            return
        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                response = await client.post(url, json=record)
            if response.status_code >= 400:
                log.warning("webhook %s returned HTTP %s", url, response.status_code)
        except Exception as exc:  # noqa: BLE001
            log.warning("webhook %s failed: %s", url, exc)

    async def alert_created(self, alert: dict[str, Any]) -> None:
        record = {
            "event": "alert.created",
            "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "alert": alert,
        }
        try:
            self._append_log(record)
        except OSError as exc:
            log.warning("could not write alerts.log: %s", exc)
        await self._post_webhook(record)

    async def alert_updated(self, alert: dict[str, Any]) -> None:
        record = {
            "event": "alert.updated",
            "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "alert": alert,
        }
        try:
            self._append_log(record)
        except OSError as exc:
            log.warning("could not write alerts.log: %s", exc)
        await self._post_webhook(record)
