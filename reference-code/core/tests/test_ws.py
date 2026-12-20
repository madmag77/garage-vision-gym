import json
import time

import pytest
from starlette.websockets import WebSocketDisconnect

from fakes import TOKEN

pytestmark = pytest.mark.db


def _next(ws, kind: str):
    """The next state (dict) or preview frame (bytes), skipping the other kind."""
    while True:
        msg = ws.receive()
        assert msg["type"] != "websocket.close", msg
        if kind == "bytes" and msg.get("bytes") is not None:
            return msg["bytes"]
        if kind == "state" and msg.get("text") is not None:
            return json.loads(msg["text"])["state"]


def _wait(predicate, timeout: float = 2.0) -> None:
    deadline = time.monotonic() + timeout
    while not predicate():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.01)


def test_the_first_message_must_authenticate(stack):
    with stack.client.websocket_connect("/live") as ws:
        ws.send_json({"type": "auth", "token": "wrong"})
        with pytest.raises(WebSocketDisconnect) as closed:
            ws.receive_text()
    assert closed.value.code == 4401


def test_state_on_connect_and_on_every_change(stack):
    with stack.client.websocket_connect("/live") as ws:
        ws.send_json({"type": "auth", "token": TOKEN})
        first = _next(ws, "state")
        assert first["state"] == "idle" and first["version"] == "0.1.0" and "vision" in first
        stack.post("/sessions", status=201)
        assert _next(ws, "state")["state"] == "watching"


def test_preview_frames_for_the_cameras_asked_for(stack):
    stack.post("/sessions", status=201)
    stack.vision.jpegs = {"side": b"\xff\xd8side", "front": b"\xff\xd8front"}
    stack.client.portal.call(stack.core.link.check)  # vision answers: previews may flow
    with stack.client.websocket_connect("/live") as ws:
        ws.send_json({"type": "auth", "token": TOKEN})
        _next(ws, "state")
        ws.send_json({"type": "preview", "cameras": ["front", "back"]})
        _wait(lambda: stack.core.hub.wanted() == {"front"})
        stack.client.portal.call(stack.app.state.relay.step)
        assert _next(ws, "bytes") == b"\x02\xff\xd8front"


def test_seen_acks_become_latency_samples(stack):
    with stack.client.websocket_connect("/live") as ws:
        ws.send_json({"type": "auth", "token": TOKEN})
        _next(ws, "state")
        ws.send_text("not json")  # ignored
        ws.send_json({"type": "seen", "t": stack.clock.t - 0.08})
        _wait(lambda: stack.get("/internal/latency")["n"] == 1)
    assert stack.get("/internal/latency")["p50_ms"] == pytest.approx(80.0, abs=0.1)


def test_a_ping_is_answered_with_a_pong(stack):
    """The dashboard's heartbeat: with nothing changing core may send nothing for minutes, so the page pings every
    15 s and treats 35 s without any message as a dead connection."""
    with stack.client.websocket_connect("/live") as ws:
        ws.send_json({"type": "auth", "token": TOKEN})
        _next(ws, "state")
        ws.send_json({"type": "ping"})
        assert ws.receive_json() == {"type": "pong"}
        ws.send_json({"type": "ping"})
        assert ws.receive_json() == {"type": "pong"}
