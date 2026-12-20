"""One bearer token (GYM_API_TOKEN) for every API client (spec §9)."""

from __future__ import annotations

import hmac

from fastapi import HTTPException, Request


def token_ok(given: object, expected: str) -> bool:
    return isinstance(given, str) and hmac.compare_digest(given.encode(), expected.encode())


def require_token(request: Request) -> None:
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not token_ok(token, request.app.state.settings.api_token):
        raise HTTPException(401, "missing or wrong bearer token", headers={"WWW-Authenticate": "Bearer"})
