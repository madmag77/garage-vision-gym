"""The FastAPI app: lifespan wiring (database, vision link, core, background tasks) and error mapping."""

from __future__ import annotations

import asyncio
import hashlib
import logging
import time
from collections.abc import Callable
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from starlette.responses import Response
from starlette.staticfiles import StaticFiles

import gymcore
from gymcore.api import router
from gymcore.config import Settings
from gymcore.db import Database
from gymcore.edits import NotFound
from gymcore.exercises import load_catalogue
from gymcore.hub import Hub
from gymcore.preview import PreviewRelay
from gymcore.service import Core, DatabaseFailed, NotApplied, Unavailable, run_ticker
from gymcore.vision import HttpVision
from gymcore.vision_link import VisionLink
from gymcore.workout import Conflict, NoSession, UnknownExercise
from gymcore.ws import live

log = logging.getLogger(__name__)


def app_version(dashboard_dir: Path | None) -> str:
    """The dashboard build's identity (hash of its index.html): the page reloads itself when it changes."""
    index = dashboard_dir / "index.html" if dashboard_dir is not None else None
    if index is None or not index.is_file():
        return gymcore.__version__
    return hashlib.sha256(index.read_bytes()).hexdigest()[:12]


class DashboardFiles(StaticFiles):
    """The dashboard build: index.html is revalidated on every load (it names the hashed assets), assets are
    cached for good."""

    def file_response(self, full_path, stat_result, scope, status_code: int = 200) -> Response:
        response = super().file_response(full_path, stat_result, scope, status_code)
        immutable = str(full_path).endswith((".js", ".css")) and "/assets/" in str(full_path)
        response.headers["Cache-Control"] = "public, max-age=31536000, immutable" if immutable else "no-cache"
        return response


def create_app(
    settings: Settings,
    vision=None,
    clock: Callable[[], float] = time.time,
    background: bool = True,
) -> FastAPI:
    """vision: a client with HttpVision's methods (tests pass a fake). background=False leaves the vision link,
    the ticker and the preview relay to the caller (tests)."""

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        db = Database(settings.database_url)
        client = vision if vision is not None else HttpVision(settings.vision_url)
        hub = Hub()
        link = VisionLink(client)
        catalogue = load_catalogue(settings.exercises_file)
        core = Core(db, link, hub, catalogue, settings.timing, clock, app_version(settings.dashboard_dir),
                    recordings_dir=settings.recordings_dir)  # fmt: skip
        await core.start()
        relay = PreviewRelay(client, hub, core.preview_active)
        app.state.core, app.state.relay = core, relay
        tasks = [asyncio.create_task(c) for c in (link.run(), run_ticker(core), relay.run())] if background else []
        try:
            yield
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            hub.close_all()
            if vision is None:
                await client.aclose()
            await db.dispose()

    # no /openapi.json, /docs or /redoc: they are served without the token
    app = FastAPI(title="gym-app core", version=gymcore.__version__, lifespan=lifespan, docs_url=None,
                  redoc_url=None, openapi_url=None)  # fmt: skip
    app.state.settings = settings

    def _error(status: int):
        async def handler(request: Request, exc: Exception) -> JSONResponse:
            return JSONResponse({"detail": str(exc)}, status_code=status)

        return handler

    app.add_exception_handler(NoSession, _error(409))
    app.add_exception_handler(Conflict, _error(409))
    app.add_exception_handler(NotFound, _error(404))
    app.add_exception_handler(ValueError, _error(422))

    async def unavailable(request: Request, exc: Unavailable) -> JSONResponse:
        """503: nothing was changed; db_problem says why: the state's whenever it has one, so the answer and the bar
        agree (otherwise an outage, unless NotApplied says)."""
        problem = request.app.state.core.db_problem() or (exc.problem if isinstance(exc, NotApplied) else "offline")
        return JSONResponse({"detail": str(exc), "db_problem": problem}, status_code=503)

    app.add_exception_handler(Unavailable, unavailable)
    app.add_exception_handler(DatabaseFailed, _error(500))

    async def unknown_exercise(request: Request, exc: UnknownExercise) -> JSONResponse:
        return JSONResponse({"detail": f"unknown exercise {exc}"}, status_code=422)

    app.add_exception_handler(UnknownExercise, unknown_exercise)

    @app.get("/healthz")
    async def healthz(request: Request) -> dict:
        core: Core = request.app.state.core
        return {"ok": True, "version": core.version, "db": await core.db.ping(), "vision": core.link.connected,
                "state": core.workout.state}  # fmt: skip

    app.include_router(router)
    app.add_api_websocket_route("/live", live)
    if settings.dashboard_dir is not None and (settings.dashboard_dir / "index.html").is_file():
        app.mount("/", DashboardFiles(directory=settings.dashboard_dir, html=True), name="dashboard")
    return app
