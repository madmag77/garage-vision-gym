"""Relays vision-live's preview JPEGs (GET /preview/<cam>.jpg, ~10 fps, keypoints drawn) to WS /live clients."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable

from gymcore.hub import CAMERA_CODES, Hub
from gymcore.vision import VisionRejected, VisionUnavailable

log = logging.getLogger(__name__)


class PreviewRelay:
    def __init__(self, vision, hub: Hub, active: Callable[[], bool], fps: float = 10.0) -> None:
        self.vision, self.hub, self.active, self.period = vision, hub, active, 1.0 / fps
        self._last: dict[str, bytes] = {}

    async def step(self) -> int:
        """Fetch each wanted camera's JPEG once; push the changed ones. Returns how many were pushed."""
        if not self.hub.clients or not self.active():
            return 0
        pushed = 0
        for camera in sorted(self.hub.wanted() & CAMERA_CODES.keys()):
            try:
                jpeg = await self.vision.preview(camera)
            except (VisionUnavailable, VisionRejected):
                return pushed
            if jpeg is None or jpeg == self._last.get(camera):
                continue
            self._last[camera] = jpeg
            self.hub.push_preview(camera, jpeg)
            pushed += 1
        return pushed

    async def run(self) -> None:
        loop = asyncio.get_running_loop()
        while True:
            started = loop.time()
            try:
                await self.step()
            except Exception:
                log.exception("preview relay step failed")
            await asyncio.sleep(max(0.0, self.period - (loop.time() - started)))
