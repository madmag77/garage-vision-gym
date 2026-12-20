"""The async database handle. Every connection has a connect and a statement timeout: core saves while holding its
lock, so a frozen Postgres must fail a call (core answers 503), not hang every request behind it."""

from __future__ import annotations

import asyncio

from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

CONNECT_TIMEOUT_S = 5.0
COMMAND_TIMEOUT_S = 10.0
PING_TIMEOUT_S = 1.0


class Database:
    def __init__(
        self,
        url: str,
        connect_timeout: float = CONNECT_TIMEOUT_S,
        command_timeout: float = COMMAND_TIMEOUT_S,
        ping_timeout: float = PING_TIMEOUT_S,
    ) -> None:
        self.engine = create_async_engine(
            url, pool_pre_ping=True, pool_size=5, pool_timeout=connect_timeout,
            connect_args={"timeout": connect_timeout, "command_timeout": command_timeout},
        )  # fmt: skip
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)
        self.ping_timeout = ping_timeout

    async def ping(self) -> bool:
        """Postgres answers within ping_timeout (/healthz). A ping that times out is cancelled in the background:
        dropping its connection can take a while longer, and /healthz does not wait for that."""
        task = asyncio.ensure_future(self._ping())
        try:
            return await asyncio.wait_for(asyncio.shield(task), self.ping_timeout)
        except TimeoutError:
            task.cancel()
            return False

    async def _ping(self) -> bool:
        try:
            async with self.engine.connect() as conn:
                await conn.execute(text("SELECT 1"))
            return True
        except Exception:
            return False

    async def dispose(self) -> None:
        await self.engine.dispose()
