import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture()
def client(tmp_path, monkeypatch):
    # configure BEFORE importing the app (settings are read at import time)
    monkeypatch.setenv("VIETFUL_SEED_PRODUCTS", "25")
    monkeypatch.setenv("VIETFUL_MUTATE_INTERVAL", "0")
    monkeypatch.setenv("VIETFUL_STATE_FILE", str(tmp_path / "state.json"))
    monkeypatch.setenv("VIETFUL_ACCESS_TTL", "300")
    sys.path.insert(0, str(ROOT / "vietful_emulator"))
    for m in [m for m in sys.modules if m == "app" or m.startswith("app.")]:
        del sys.modules[m]
    from fastapi.testclient import TestClient
    from app.main import app
    with TestClient(app) as c:
        yield c
    sys.path.remove(str(ROOT / "vietful_emulator"))
    for m in [m for m in sys.modules if m == "app" or m.startswith("app.")]:
        del sys.modules[m]


@pytest.fixture()
def auth_headers(client):
    r = client.post("/auth/realms/aad/protocol/openid-connect/token",
                    data={"grant_type": "client_credentials", "client_id": "cdms", "client_secret": "dev-secret"})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}
