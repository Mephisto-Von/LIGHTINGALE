"""Runtime configuration for the LIGHTINGALE internet bridge."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


@dataclass
class Settings:
    data_dir: Path = field(default_factory=lambda: REPO_ROOT / "backend" / "data")
    db_path: Path | None = None
    dashboard_dir: Path = field(default_factory=lambda: REPO_ROOT / "dashboard")
    relay_token: str = "lightingale-dev-token"
    psk: str = ""  # optional pre-shared key for 4-byte SOS MICs
    require_mic: bool = False
    enable_demo: bool = True
    rescue_webhook_url: str = ""
    node_names: dict[str, str] = field(default_factory=dict)
    relay_positions: dict[str, dict[str, float]] = field(default_factory=dict)
    online_window_seconds: int = 900
    relay_heartbeat_expected_seconds: int = 300

    def __post_init__(self) -> None:
        self.data_dir = Path(self.data_dir)
        if self.db_path is None:
            self.db_path = self.data_dir / "lightingale.db"
        self.db_path = Path(self.db_path)
        self.dashboard_dir = Path(self.dashboard_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)

    @property
    def alerts_log_path(self) -> Path:
        return self.data_dir / "alerts.log"

    @classmethod
    def from_env(cls) -> "Settings":
        node_names: dict[str, str] = {}
        raw_names = os.environ.get("LIGHTINGALE_NODE_NAMES", "").strip()
        if raw_names:
            try:
                parsed = json.loads(raw_names)
                if isinstance(parsed, dict):
                    node_names = {str(k).lower(): str(v) for k, v in parsed.items()}
            except json.JSONDecodeError:
                pass
        relay_positions: dict[str, dict[str, float]] = {}
        raw_positions = os.environ.get("LIGHTINGALE_RELAY_POSITIONS", "").strip()
        if raw_positions:
            try:
                parsed_positions = json.loads(raw_positions)
                if isinstance(parsed_positions, dict):
                    for key, pos in parsed_positions.items():
                        if isinstance(pos, dict) and "lat" in pos and "lon" in pos:
                            relay_positions[str(key).lower()] = {
                                "lat": float(pos["lat"]),
                                "lon": float(pos["lon"]),
                            }
            except (json.JSONDecodeError, TypeError, ValueError):
                pass
        data_dir = Path(os.environ.get("LIGHTINGALE_DATA_DIR", REPO_ROOT / "backend" / "data"))
        return cls(
            data_dir=data_dir,
            db_path=Path(os.environ.get("LIGHTINGALE_DB", data_dir / "lightingale.db")),
            dashboard_dir=Path(os.environ.get("LIGHTINGALE_DASHBOARD_DIR", REPO_ROOT / "dashboard")),
            relay_token=os.environ.get("LIGHTINGALE_RELAY_TOKEN", "lightingale-dev-token"),
            psk=os.environ.get("LIGHTINGALE_PSK", ""),
            require_mic=_env_bool("LIGHTINGALE_REQUIRE_MIC", False),
            enable_demo=_env_bool("LIGHTINGALE_ENABLE_DEMO", True),
            rescue_webhook_url=os.environ.get("LIGHTINGALE_RESCUE_WEBHOOK_URL", ""),
            node_names=node_names,
            relay_positions=relay_positions,
            online_window_seconds=int(os.environ.get("LIGHTINGALE_ONLINE_WINDOW_SECONDS", "900")),
        )
