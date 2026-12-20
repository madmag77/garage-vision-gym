"""Schema migrations (Alembic) without an alembic.ini: `gymcore migrate`, `gymcore serve --migrate`, the tests."""

from __future__ import annotations

from pathlib import Path

from alembic import command
from alembic.config import Config

MIGRATIONS = Path(__file__).with_name("migrations")


def alembic_config(url: str) -> Config:
    cfg = Config()
    cfg.set_main_option("script_location", str(MIGRATIONS))
    cfg.set_main_option("sqlalchemy.url", url.replace("%", "%%"))  # ConfigParser interpolation
    return cfg


def upgrade(url: str, revision: str = "head") -> None:
    """Bring the database at `url` (postgresql+asyncpg://...) to `revision`. Call from synchronous code only."""
    command.upgrade(alembic_config(url), revision)


def downgrade(url: str, revision: str) -> None:
    """Take the database at `url` back to `revision` (tests only). Call from synchronous code only."""
    command.downgrade(alembic_config(url), revision)
