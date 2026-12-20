import json
import logging
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from gymvision.cli import main
from gymvision.live.control import serve_control
from gymvision.live.events import HttpSink, make_sink


def _wait(predicate, timeout: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() > deadline:
            return False
        time.sleep(0.01)
    return True


class _Core:
    """A stand-in for core's POST /internal/vision/events that keeps (Authorization, event) pairs."""

    def __init__(self) -> None:
        received = self.received = []

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:  # noqa: N802
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                received.append((self.headers.get("Authorization"), json.loads(body)))
                self.send_response(204)
                self.end_headers()

            def log_message(self, *args) -> None:
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_port}/internal/vision/events"

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


@pytest.mark.parametrize("token, header", [("abc", "Bearer abc"), (None, None)])
def test_the_http_sink_sends_the_bearer_token(token, header):
    core = _Core()
    try:
        sink = make_sink(core.url, token=token)
        sink.send({"type": "mode", "t": 1.0, "mode": "off", "exercise": None})
        sink.close(timeout=5)
    finally:
        core.close()
    assert core.received == [(header, {"type": "mode", "t": 1.0, "mode": "off", "exercise": None})]


def test_a_token_core_refuses_is_loud_and_the_events_wait(caplog):
    answer = {"status": 401}
    sink = HttpSink("http://unused", backoff=(0.01, 0.05), post=lambda url, event, timeout: answer["status"])
    with caplog.at_level(logging.ERROR):
        sink.send({"type": "rep", "t": 1.0})
        assert _wait(lambda: sink.stats["auth_failed"] >= 2)
        assert sink.stats["auth_failing"] is True and sink.stats["sent"] == 0 and sink.stats["rejected"] == 0
        answer["status"] = 204  # the token was fixed: core restarted with the right one
        assert _wait(lambda: sink.stats["sent"] == 1)
    sink.close()
    assert sink.stats["auth_failing"] is False
    assert sum("GYM_API_TOKEN" in r.getMessage() for r in caplog.records if r.levelno == logging.ERROR) >= 2


def test_the_control_server_listens_on_loopback_by_default():
    server = serve_control(object(), 0)
    try:
        assert server.server_address[0] == "127.0.0.1"
    finally:
        server.shutdown()
        server.server_close()


def test_live_reads_the_token_from_the_environment(monkeypatch):
    monkeypatch.setenv("GYM_API_TOKEN", "from-env")
    core = _Core()
    try:
        argv = ["live", "--simulate", "--sim-reps", "1", "--sim-speed", "8", "--exercise", "squat",
                "--events", core.url, "--control-port", "0", "--exit-at-end"]  # fmt: skip
        assert main(argv) == 0
    finally:
        core.close()
    assert core.received and {auth for auth, _ in core.received} == {"Bearer from-env"}
    assert "rep" in {event["type"] for _, event in core.received}
