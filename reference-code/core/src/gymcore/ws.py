"""WS /live (M3 plan Decision 10). Client -> server: {"type": "auth", "token"} first (within 5 s, else close 4401),
then {"type": "preview", "cameras": [...]}, {"type": "seen", "t": <rep t>} and {"type": "ping"} (the dashboard's
heartbeat, every 15 s). Server -> client: {"type": "state", "state": {...}} text frames, {"type": "pong"} for each
ping, and binary preview frames (1 camera byte + JPEG). Other messages are ignored."""

from __future__ import annotations

import asyncio
import json

from fastapi import WebSocket, WebSocketDisconnect

from gymcore.auth import token_ok
from gymcore.hub import CAMERA_CODES, Client

AUTH_TIMEOUT_S = 5.0
UNAUTHORIZED = 4401


async def live(ws: WebSocket) -> None:
    await ws.accept()
    core = ws.app.state.core
    try:
        first = json.loads(await asyncio.wait_for(ws.receive_text(), AUTH_TIMEOUT_S))
    except WebSocketDisconnect:
        return
    except (TimeoutError, ValueError, KeyError):
        first = None
    if not (isinstance(first, dict) and first.get("type") == "auth"
            and token_ok(first.get("token"), ws.app.state.settings.api_token)):  # fmt: skip
        await ws.close(code=UNAUTHORIZED, reason="unauthorized")
        return
    client = Client(ws.send_text, ws.send_bytes)
    core.hub.add(client)
    client.push_state(core.state_text())
    writer = asyncio.create_task(client.writer())
    try:
        while True:
            try:
                msg = json.loads(await ws.receive_text())
            except (ValueError, KeyError):  # not JSON, or a binary frame
                continue
            if not isinstance(msg, dict):
                continue
            if msg.get("type") == "preview" and isinstance(msg.get("cameras"), list):
                client.cameras = tuple(c for c in msg["cameras"] if c in CAMERA_CODES)
            elif msg.get("type") == "seen" and isinstance(msg.get("t"), int | float):
                core.seen(float(msg["t"]))
            elif msg.get("type") == "ping":
                client.pong()
    except WebSocketDisconnect:
        pass
    finally:
        core.hub.remove(client)
        client.close()
        writer.cancel()
