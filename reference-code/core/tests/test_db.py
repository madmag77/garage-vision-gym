"""The database handle's timeouts: a frozen Postgres (it accepts connections and never answers) must not hang
/healthz, nor anything core does while holding its lock."""

import socket
import time

import pytest
from sqlalchemy import text

from gymcore.db import Database


@pytest.fixture
def frozen_url():
    """A server that takes TCP connections and never says anything, like a frozen (SIGSTOPped) Postgres."""
    with socket.socket() as server:
        server.bind(("127.0.0.1", 0))
        server.listen(16)  # never accepted: connections complete in the backlog and then wait forever
        yield f"postgresql+asyncpg://gym:x@127.0.0.1:{server.getsockname()[1]}/gym"


async def test_ping_answers_false_within_a_second_when_postgres_is_frozen(frozen_url):
    db = Database(frozen_url)
    try:
        started = time.monotonic()
        assert await db.ping() is False
        assert time.monotonic() - started < 2.0
    finally:
        await db.dispose()


async def test_connecting_to_a_frozen_postgres_times_out(frozen_url):
    db = Database(frozen_url, connect_timeout=0.5)
    try:
        started = time.monotonic()
        with pytest.raises(TimeoutError):
            async with db.sessions() as s:
                await s.execute(text("SELECT 1"))
        assert time.monotonic() - started < 2.0
    finally:
        await db.dispose()


@pytest.mark.db
async def test_a_statement_that_hangs_times_out(db_url):
    db = Database(db_url, command_timeout=0.5)
    try:
        started = time.monotonic()
        with pytest.raises(TimeoutError):
            async with db.sessions() as s:
                await s.execute(text("SELECT pg_sleep(5)"))
        assert time.monotonic() - started < 2.0
    finally:
        await db.dispose()


def test_healthz_answers_while_postgres_is_frozen(stack, frozen_url):
    real = stack.core.db
    stack.core.db = Database(frozen_url)
    try:
        started = time.monotonic()
        r = stack.client.get("/healthz")
        assert r.status_code == 200 and r.json()["db"] is False and time.monotonic() - started < 2.0
    finally:
        stack.client.portal.call(stack.core.db.dispose)
        stack.core.db = real
