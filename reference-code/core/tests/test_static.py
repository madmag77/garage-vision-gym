import hashlib

import pytest
from fastapi.testclient import TestClient

from gymcore.app import create_app
from gymcore.config import Settings

from fakes import TOKEN, Clock, FakeVision

pytestmark = pytest.mark.db


def test_core_serves_the_dashboard_build(db_url, tmp_path):
    index = b"<!doctype html><title>Gym</title>"
    (tmp_path / "index.html").write_bytes(index)
    (tmp_path / "assets").mkdir()
    (tmp_path / "assets" / "index-abc123.js").write_text("console.log(1)")
    settings = Settings(database_url=db_url, api_token=TOKEN, dashboard_dir=tmp_path)
    app = create_app(settings, vision=FakeVision(), clock=Clock(), background=False)
    with TestClient(app) as client:
        r = client.get("/")
        assert r.status_code == 200 and "<title>Gym</title>" in r.text and r.headers["cache-control"] == "no-cache"
        r = client.get("/assets/index-abc123.js")
        assert r.status_code == 200 and "immutable" in r.headers["cache-control"]
        assert client.get("/healthz").json()["version"] == hashlib.sha256(index).hexdigest()[:12]
        assert client.get("/sessions/current").status_code == 401  # API routes win over the files
        assert client.get("/missing.js").status_code == 404
        with client.websocket_connect("/live") as ws:  # and the WebSocket route too
            ws.send_json({"type": "auth", "token": TOKEN})
            assert ws.receive_json()["type"] == "state"


def test_without_a_build_nothing_is_served_at_the_root(db_url, tmp_path):
    settings = Settings(database_url=db_url, api_token=TOKEN, dashboard_dir=tmp_path)  # no index.html
    app = create_app(settings, vision=FakeVision(), clock=Clock(), background=False)
    with TestClient(app) as client:
        assert client.get("/").status_code == 404
        assert client.get("/healthz").status_code == 200
