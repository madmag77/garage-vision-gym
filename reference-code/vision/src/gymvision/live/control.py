"""vision-live's HTTP server: POST /control (core -> vision), GET /health, GET /preview/<camera>.jpg."""

from __future__ import annotations

import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PREVIEW = re.compile(r"^/preview/(\w+)\.jpg$")
MAX_BODY = 64 * 1024  # a command is a few dozen bytes


class _Handler(BaseHTTPRequestHandler):
    timeout = 5.0  # seconds a request may take to arrive (a short body would hold a thread forever otherwise)

    def _send(self, status: int, body: bytes, content_type: str = "application/json") -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, status: int, data: dict) -> None:
        self._send(status, json.dumps(data, default=str).encode())

    def do_POST(self) -> None:  # noqa: N802
        if self.path != "/control":
            self._json(404, {"error": "not found"})
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if length < 0:
            self.close_connection = True
            self._json(400, {"error": "bad Content-Length"})
            return
        if length > MAX_BODY:
            self.close_connection = True  # the body is not read
            self._json(413, {"error": f"a command is at most {MAX_BODY} bytes"})
            return
        try:
            body = self.rfile.read(length)
        except TimeoutError:
            self.close_connection = True
            self._json(408, {"error": "the body did not arrive"})
            return
        try:
            command = json.loads(body)
            if not isinstance(command, dict):
                raise ValueError("expected a JSON object")
            self.server.app.submit(command)
        except ValueError as exc:
            self._json(400, {"error": str(exc)})
            return
        self._json(200, {"ok": True})

    def do_GET(self) -> None:  # noqa: N802
        if self.path == "/health":
            self._json(200, self.server.app.state())
            return
        match = PREVIEW.match(self.path)
        jpeg = self.server.app.preview(match.group(1)) if match else None
        if jpeg is None:
            self._json(404, {"error": "no such preview"})
            return
        self._send(200, jpeg, "image/jpeg")

    def log_message(self, *args) -> None:
        pass


def serve_control(app, port: int, host: str = "127.0.0.1", timeout: float = _Handler.timeout) -> ThreadingHTTPServer:
    """POST /control can turn the cameras on: it listens on loopback unless told otherwise (core runs on the same
    host). Port 0 picks a free port. timeout: how long a handler waits for a request (or its body)."""
    server = ThreadingHTTPServer((host, port), type("Handler", (_Handler,), {"timeout": timeout}))
    server.app = app
    threading.Thread(target=server.serve_forever, args=(0.1,), name="control", daemon=True).start()
    return server
