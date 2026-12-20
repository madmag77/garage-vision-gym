"""A throwaway Postgres 17 for the tests. GYM_TEST_DATABASE_URL (postgresql://user:pass@host:port/postgres, a server
we may create databases on) if set, else a container started with the docker or podman CLI: tmpfs data, published on
a random loopback port, removed afterwards. Each test session gets a fresh database."""

from __future__ import annotations

import asyncio
import os
import shutil
import subprocess
import time
import uuid
from dataclasses import dataclass

import asyncpg

IMAGE = "postgres:17-alpine"


@dataclass
class Server:
    admin_url: str  # plain libpq URL (asyncpg)
    container: str | None = None
    cli: str | None = None

    def stop(self) -> None:
        if self.container:
            subprocess.run([self.cli, "rm", "-f", self.container], capture_output=True)


def _cli() -> str | None:
    return next((c for c in ("docker", "podman") if shutil.which(c)), None)


async def _execute(url: str, sql: str) -> None:
    conn = await asyncpg.connect(url, timeout=5)
    try:
        await conn.execute(sql)
    finally:
        await conn.close()


def _wait_ready(url: str, timeout: float = 60.0) -> None:
    deadline = time.monotonic() + timeout
    while True:
        try:
            asyncio.run(_execute(url, "SELECT 1"))
            return
        except Exception as exc:  # refused while the image runs initdb, then restarts
            if time.monotonic() > deadline:
                raise RuntimeError(f"Postgres did not come up: {exc}") from exc
            time.sleep(0.5)


def start_server() -> Server:
    url = os.environ.get("GYM_TEST_DATABASE_URL")
    if url:
        return Server(url)
    cli = _cli()
    if cli is None:
        raise RuntimeError("neither docker nor podman is installed")
    name = os.environ.get("GYM_TEST_PG_PREFIX", "gymcore-test-") + uuid.uuid4().hex[:8]
    # CI sets GYM_TEST_RUN to its run id and removes every container with this label after the job, however it ended;
    # and at the start of each core job, any test container started (Unix seconds) over 30 minutes ago
    label = f"gymcore.test-run={os.environ.get('GYM_TEST_RUN', 'local')}"
    started = f"gymcore.test-started={int(time.time())}"
    subprocess.run(
        [cli, "run", "-d", "--rm", "--name", name, "--label", label, "--label", started, "-e", "POSTGRES_PASSWORD=test",
         "-p", "127.0.0.1::5432", "--tmpfs", "/var/lib/postgresql/data", IMAGE],
        check=True, capture_output=True, text=True,
    )  # fmt: skip
    try:
        out = subprocess.run([cli, "port", name, "5432/tcp"], check=True, capture_output=True, text=True).stdout
        port = int(out.splitlines()[0].rsplit(":", 1)[1])
        server = Server(f"postgresql://postgres:test@127.0.0.1:{port}/postgres", name, cli)
        _wait_ready(server.admin_url)
        return server
    except BaseException:
        subprocess.run([cli, "rm", "-f", name], capture_output=True)
        raise


def create_database(admin_url: str) -> str:
    """A new empty database; returns its SQLAlchemy (asyncpg) URL."""
    name = "gymtest_" + uuid.uuid4().hex[:10]
    asyncio.run(_execute(admin_url, f'CREATE DATABASE "{name}"'))
    return admin_url.rsplit("/", 1)[0].replace("postgresql://", "postgresql+asyncpg://", 1) + f"/{name}"


def drop_database(admin_url: str, url: str) -> None:
    name = url.rsplit("/", 1)[1]
    asyncio.run(_execute(admin_url, f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))


def plain(url: str) -> str:
    """SQLAlchemy URL -> asyncpg URL."""
    return url.replace("postgresql+asyncpg://", "postgresql://", 1)
