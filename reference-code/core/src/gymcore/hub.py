"""WebSocket clients of WS /live. Each client has latest-wins slots (one state, one JPEG per camera) drained by its
own writer task, so a slow client skips stale frames and never holds up the others or the workout."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable

CAMERA_CODES = {"side": 0x01, "front": 0x02}
PONG = '{"type": "pong"}'


class Client:
    def __init__(
        self,
        send_text: Callable[[str], Awaitable[None]],
        send_bytes: Callable[[bytes], Awaitable[None]],
    ) -> None:
        self._send_text, self._send_bytes = send_text, send_bytes
        self.cameras: tuple[str, ...] = ("side",)
        self.closed = False
        self._state: str | None = None
        self._pong = False
        self._previews: dict[str, bytes] = {}
        self._wake = asyncio.Event()

    def push_state(self, text: str) -> None:
        self._state = text
        self._wake.set()

    def pong(self) -> None:
        """Answer the dashboard's heartbeat ping (ws.py)."""
        self._pong = True
        self._wake.set()

    def push_preview(self, camera: str, jpeg: bytes) -> None:
        if camera in self.cameras:
            self._previews[camera] = jpeg
            self._wake.set()

    def close(self) -> None:
        self.closed = True
        self._wake.set()

    async def writer(self) -> None:
        try:
            while not self.closed:
                await self._wake.wait()
                self._wake.clear()
                if self._state is not None:
                    text, self._state = self._state, None
                    await self._send_text(text)
                if self._pong:
                    self._pong = False
                    await self._send_text(PONG)
                while self._previews and not self.closed:
                    camera, jpeg = self._previews.popitem()
                    await self._send_bytes(bytes([CAMERA_CODES[camera]]) + jpeg)
        except Exception:  # the socket went away; ws.py removes the client
            self.closed = True


class Hub:
    def __init__(self) -> None:
        self.clients: set[Client] = set()

    def add(self, client: Client) -> None:
        self.clients.add(client)

    def remove(self, client: Client) -> None:
        self.clients.discard(client)

    def push_state(self, text: str) -> None:
        for client in list(self.clients):
            client.push_state(text)

    def push_preview(self, camera: str, jpeg: bytes) -> None:
        for client in list(self.clients):
            client.push_preview(camera, jpeg)

    def wanted(self) -> set[str]:
        return {camera for client in self.clients for camera in client.cameras}

    def close_all(self) -> None:
        for client in list(self.clients):
            client.close()
        self.clients.clear()
