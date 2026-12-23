"""FastAPI application: LIGHTINGALE internet bridge + operations console host."""

from __future__ import annotations

import csv
import io
import secrets
import time
from datetime import datetime, timezone
from typing import Any

from fastapi import Depends, FastAPI, Header, HTTPException, Query, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, PlainTextResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from lg_protocol import NEED_LABELS, NEED_PRIORITY

from .config import Settings
from .db import Database
from .notifier import Notifier
from .schemas import ALL_STATUSES, AlertUpdateIn, DemoHeartbeatIn, DemoSosIn, RelayFrameIn
from .services import (
    DEMO_RELAYS,
    DEMO_SCENARIOS,
    AlertService,
    ServiceError,
)
from .ws import ConnectionManager

API_VERSION = "1.0.0"


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings.from_env()
    db = Database(settings.db_path)
    hub = ConnectionManager()
    notifier = Notifier(settings)
    service = AlertService(db, settings, hub, notifier)

    app = FastAPI(
        title="LIGHTINGALE Bridge API",
        description=(
            "Offline emergency messaging bridge for LoRa/HF mesh SOS traffic. "
            "Relays post decoded LoRa frames here; rescue coordinators triage alerts on the dashboard."
        ),
        version=API_VERSION,
        docs_url="/api/docs",
        redoc_url=None,
        openapi_url="/api/openapi.json",
    )
    app.state.settings = settings
    app.state.db = db
    app.state.hub = hub
    app.state.notifier = notifier
    app.state.service = service

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.exception_handler(ServiceError)
    async def _service_error_handler(_request, exc: ServiceError):
        return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})

    def require_relay_token(
        x_relay_token: str | None = Header(default=None, alias="X-Relay-Token"),
        authorization: str | None = Header(default=None),
    ) -> None:
        expected = settings.relay_token
        if not expected:
            return
        supplied = x_relay_token
        if supplied is None and authorization and authorization.lower().startswith("bearer "):
            supplied = authorization[7:].strip()
        if supplied is None or not secrets.compare_digest(supplied, expected):
            raise HTTPException(
                status_code=401,
                detail="invalid or missing relay token (send X-Relay-Token)",
                headers={"WWW-Authenticate": "Bearer"},
            )

    # ------------------------------------------------------------------ #
    # Health & meta
    # ------------------------------------------------------------------ #

    @app.get("/api/v1/health", tags=["system"])
    async def health() -> dict[str, Any]:
        return {
            "status": "ok" if db.ping() else "degraded",
            "service": "lightingale-bridge",
            "version": API_VERSION,
            "time": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "db": "ok" if db.ping() else "error",
            "demo_enabled": settings.enable_demo,
            "auth_required": bool(settings.relay_token),
            "ws_clients": hub.count,
        }

    # ------------------------------------------------------------------ #
    # Relay ingest
    # ------------------------------------------------------------------ #

    @app.post("/api/v1/relay/frames", tags=["relay"], dependencies=[Depends(require_relay_token)])
    async def ingest_relay_frame(payload: RelayFrameIn) -> dict[str, Any]:
        frame = bytes.fromhex(payload.frame)
        return await service.ingest_frame(
            relay_id=payload.relay_id,
            frame=frame,
            rssi=payload.rssi,
            snr=payload.snr,
            hop_count=payload.hop_count,
            source="lora",
        )

    @app.post("/api/v1/relay/heartbeat", tags=["relay"], dependencies=[Depends(require_relay_token)])
    async def relay_heartbeat_shortcut(payload: DemoHeartbeatIn) -> dict[str, Any]:
        """Convenience endpoint for a relay that reports health as JSON instead of a binary frame."""
        return await service.demo_heartbeat(payload)

    # ------------------------------------------------------------------ #
    # Alerts
    # ------------------------------------------------------------------ #

    @app.get("/api/v1/alerts", tags=["alerts"])
    async def list_alerts(
        status: str | None = Query(default=None),
        active_only: bool = Query(default=False),
        need: int | None = Query(default=None, ge=0, le=7),
        limit: int = Query(default=200, ge=1, le=500),
    ) -> dict[str, Any]:
        if status is not None and status not in ALL_STATUSES:
            raise HTTPException(status_code=422, detail=f"unknown status '{status}'")
        alerts = service.list_alerts(status=status, active_only=active_only, need=need, limit=limit)
        return {"alerts": alerts, "count": len(alerts)}

    @app.get("/api/v1/alerts/{alert_id}", tags=["alerts"])
    async def get_alert(alert_id: int) -> dict[str, Any]:
        return service.get_alert(alert_id)

    @app.patch("/api/v1/alerts/{alert_id}", tags=["alerts"])
    async def update_alert(alert_id: int, payload: AlertUpdateIn) -> dict[str, Any]:
        try:
            return await service.update_alert(
                alert_id, status=payload.status, note=payload.note, assigned_to=payload.assigned_to
            )
        except ServiceError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    @app.get("/api/v1/export/alerts.csv", tags=["alerts"])
    async def export_alerts_csv() -> StreamingResponse:
        alerts = service.list_alerts(limit=500)
        buffer = io.StringIO()
        fields = [
            "id", "received_at", "status", "priority", "need", "need_label", "people", "battery",
            "latitude", "longitude", "accuracy_m", "text", "device_id", "device_name", "relay_id",
            "relay_name", "rssi", "snr", "hops", "duplicates", "source", "assigned_to", "last_note",
        ]
        writer = csv.DictWriter(buffer, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        for alert in alerts:
            writer.writerow(alert)
        buffer.seek(0)
        stamp = time.strftime("%Y%m%d-%H%M%S", time.gmtime())
        return StreamingResponse(
            iter([buffer.getvalue()]),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="lightingale-alerts-{stamp}.csv"'},
        )

    # ------------------------------------------------------------------ #
    # Nodes & stats
    # ------------------------------------------------------------------ #

    @app.get("/api/v1/nodes", tags=["network"])
    async def list_nodes() -> dict[str, Any]:
        nodes = service.list_nodes()
        return {"nodes": nodes, "count": len(nodes)}

    @app.get("/api/v1/stats", tags=["network"])
    async def stats() -> dict[str, Any]:
        return service.get_stats()

    # ------------------------------------------------------------------ #
    # Live WebSocket
    # ------------------------------------------------------------------ #

    @app.websocket("/ws")
    async def websocket_endpoint(websocket: WebSocket) -> None:
        await hub.connect(websocket)
        try:
            await websocket.send_json({"type": "hello", "data": {"stats": service.get_stats()}})
            while True:
                text = await websocket.receive_text()
                if text.strip().lower() == "ping":
                    await websocket.send_json({"type": "pong", "data": {"time": time.time()}})
        except WebSocketDisconnect:
            pass
        except Exception:  # noqa: BLE001 - never let a socket error reach the server log as a crash
            pass
        finally:
            await hub.disconnect(websocket)

    # ------------------------------------------------------------------ #
    # Demo / simulation controls
    # ------------------------------------------------------------------ #

    if settings.enable_demo:

        @app.post("/api/v1/demo/sos", tags=["demo"])
        async def demo_sos(payload: DemoSosIn | None = None) -> dict[str, Any]:
            return await service.demo_sos(payload or DemoSosIn())

        @app.post("/api/v1/demo/heartbeat", tags=["demo"])
        async def demo_heartbeat(payload: DemoHeartbeatIn) -> dict[str, Any]:
            return await service.demo_heartbeat(payload)

        @app.post("/api/v1/demo/seed", tags=["demo"])
        async def demo_seed() -> dict[str, Any]:
            return await service.seed_demo()

        @app.delete("/api/v1/demo/data", tags=["demo"])
        async def demo_clear() -> dict[str, Any]:
            return await service.clear_demo()

        @app.get("/api/v1/demo/scenarios", tags=["demo"])
        async def demo_scenarios() -> dict[str, Any]:
            return {
                "scenarios": [
                    {
                        "key": key,
                        "need": s["need"],
                        "need_label": NEED_LABELS[s["need"]],
                        "priority": NEED_PRIORITY[s["need"]],
                        "text": s["text"],
                        "latitude": s["latitude"],
                        "longitude": s["longitude"],
                        "relay_id": DEMO_RELAYS[s["relay"]]["id"],
                        "relay_name": DEMO_RELAYS[s["relay"]]["name"],
                    }
                    for key, s in DEMO_SCENARIOS.items()
                ],
                "relays": [
                    {"id": r["id"], "name": r["name"], "latitude": r["lat"], "longitude": r["lon"]}
                    for r in DEMO_RELAYS.values()
                ],
            }

    # ------------------------------------------------------------------ #
    # Dashboard static files (mounted last so /api and /ws win)
    # ------------------------------------------------------------------ #

    else:

        @app.api_route(
            "/api/v1/demo/{rest:path}",
            methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
            include_in_schema=False,
        )
        async def demo_disabled(rest: str) -> dict[str, Any]:
            raise HTTPException(status_code=404, detail="demo endpoints are disabled on this bridge")

    # Mounted last so /api, /ws and /api/docs always win over the static files.
    if settings.dashboard_dir.exists():
        app.mount("/", StaticFiles(directory=str(settings.dashboard_dir), html=True), name="dashboard")
    else:

        @app.get("/", include_in_schema=False)
        async def fallback_root() -> PlainTextResponse:
            return PlainTextResponse("LIGHTINGALE bridge is running (dashboard folder not found).")

    return app


app = create_app()
