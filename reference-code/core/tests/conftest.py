import asyncio
import os

import asyncpg
import pytest

from gymcore.migrate import upgrade

from pg import create_database, drop_database, plain, start_server

TABLES = "coaching, reps, recordings, sets, exercise_blocks, jobs, sessions, exercises, body_measurements"


@pytest.fixture(scope="session")
def pg_server():
    """The Postgres server for the whole test session (skipped without Postgres, failed with GYM_REQUIRE_DB=1)."""
    try:
        server = start_server()
    except Exception as exc:
        if os.environ.get("GYM_REQUIRE_DB") == "1":
            pytest.fail(f"no Postgres for the database tests: {exc}")
        pytest.skip(f"no Postgres (start podman or docker, or set GYM_TEST_DATABASE_URL): {exc}")
    try:
        yield server
    finally:
        server.stop()


@pytest.fixture(scope="session")
def pg_database(pg_server):
    """A migrated database for the whole test session."""
    url = create_database(pg_server.admin_url)
    try:
        upgrade(url)
        yield url
    finally:
        drop_database(pg_server.admin_url, url)


async def _truncate(url: str) -> None:
    conn = await asyncpg.connect(plain(url))
    try:
        await conn.execute(f"TRUNCATE {TABLES} RESTART IDENTITY CASCADE")
    finally:
        await conn.close()


@pytest.fixture
def db_url(pg_database):
    """The test database, emptied before each test."""
    asyncio.run(_truncate(pg_database))
    return pg_database


from dataclasses import dataclass  # noqa: E402

from fastapi.testclient import TestClient  # noqa: E402

from gymcore.app import create_app  # noqa: E402
from gymcore.config import Settings  # noqa: E402
from gymcore.service import Core  # noqa: E402

from fakes import TOKEN, Clock, FakeVision  # noqa: E402

AUTH = {"Authorization": f"Bearer {TOKEN}"}


@dataclass
class Stack:
    """core's whole app on the test database, with a fake vision and a settable clock; background tasks off, so
    tests deliver vision commands (flush) and timers (tick) themselves."""

    client: TestClient
    vision: FakeVision
    clock: Clock
    core: Core
    app: object

    def call(self, method: str, path: str, json=None, status: int = 200):
        r = self.client.request(method, path, json=json, headers=AUTH)
        assert r.status_code == status, f"{method} {path}: {r.status_code} {r.text}"
        return r.json() if r.content else None

    def post(self, path: str, json=None, status: int = 200):
        return self.call("POST", path, json, status)

    def get(self, path: str, status: int = 200):
        return self.call("GET", path, None, status)

    def put(self, path: str, json=None, status: int = 200):
        return self.call("PUT", path, json, status)

    def state(self) -> dict:
        return self.get("/sessions/current")

    def event(self, data: dict, at: float | None = None, status: int = 204) -> None:
        if at is not None:
            self.clock.t = at
        self.post("/internal/vision/events", data, status)

    def flush(self) -> None:
        self.client.portal.call(self.core.link.flush)

    def tick(self, at: float) -> None:
        self.clock.t = at
        self.client.portal.call(self.core.tick)


def make_stack(db_url: str, clock: Clock | None = None, vision: FakeVision | None = None):
    vision, clock = vision or FakeVision(), clock or Clock()
    app = create_app(Settings(database_url=db_url, api_token=TOKEN), vision=vision, clock=clock, background=False)
    return app, vision, clock


@pytest.fixture
def stack(db_url):
    app, vision, clock = make_stack(db_url)
    with TestClient(app) as client:
        yield Stack(client, vision, clock, app.state.core, app)
