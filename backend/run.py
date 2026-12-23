"""Run the LIGHTINGALE bridge locally:  python backend/run.py"""

from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import uvicorn  # noqa: E402

if __name__ == "__main__":
    host = os.environ.get("LIGHTINGALE_HOST", "127.0.0.1")
    port = int(os.environ.get("LIGHTINGALE_PORT", "8000"))
    reload_enabled = os.environ.get("LIGHTINGALE_RELOAD", "").lower() in {"1", "true", "yes"}
    uvicorn.run("backend.app.main:app", host=host, port=port, reload=reload_enabled, log_level="info")
