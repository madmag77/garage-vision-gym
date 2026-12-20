"""HTTP client for vision-live's control server (M2 plan Task 29): POST /control, GET /health, GET /preview/<cam>.jpg.
Vision binds it to loopback (Task 21), so no token is needed on this side."""

from __future__ import annotations

import httpx


class VisionUnavailable(Exception):
    """vision-live did not answer (not running, restarting, or a 5xx)."""


class VisionRejected(Exception):
    """vision-live answered 4xx: the command is invalid and resending it will not help."""


class HttpVision:
    def __init__(self, base_url: str, timeout: float = 2.0, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._client = httpx.AsyncClient(base_url=base_url, timeout=timeout, transport=transport)

    async def _request(self, method: str, path: str, **kwargs) -> httpx.Response:
        try:
            response = await self._client.request(method, path, **kwargs)
        except httpx.HTTPError as exc:
            raise VisionUnavailable(f"{method} {path}: {exc}") from exc
        if response.status_code >= 500:
            raise VisionUnavailable(f"{method} {path}: HTTP {response.status_code}")
        return response

    async def control(self, command: dict) -> None:
        response = await self._request("POST", "/control", json=command)
        if response.status_code >= 400:
            raise VisionRejected(f"{command}: HTTP {response.status_code} {response.text[:200]}")

    async def health(self) -> dict:
        response = await self._request("GET", "/health")
        if response.status_code != 200:
            raise VisionUnavailable(f"GET /health: HTTP {response.status_code}")
        return response.json()

    async def preview(self, camera: str) -> bytes | None:
        response = await self._request("GET", f"/preview/{camera}.jpg")
        return response.content if response.status_code == 200 else None

    async def aclose(self) -> None:
        await self._client.aclose()
