from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app.config import Settings
from backend.app.main import create_app

REPO_ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture()
def make_settings(tmp_path):
    def _make(**overrides):
        defaults = dict(
            data_dir=tmp_path / "data",
            db_path=tmp_path / "data" / "test.db",
            dashboard_dir=REPO_ROOT / "dashboard",
            relay_token="test-token",
            psk="",
            require_mic=False,
            enable_demo=True,
            rescue_webhook_url="",
            node_names={},
        )
        defaults.update(overrides)
        return Settings(**defaults)

    return _make


@pytest.fixture()
def settings(make_settings):
    return make_settings()


@pytest.fixture()
def app(settings):
    return create_app(settings)


@pytest.fixture()
def client(app):
    with TestClient(app) as test_client:
        yield test_client
