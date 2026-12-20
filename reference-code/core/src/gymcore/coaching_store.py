"""The coaching table (form-feedback spec §3): append-only, the newest row per exercise is the current record."""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import distinct_on

from gymcore.coaching import Coaching, CoachingIn
from gymcore.db import Database
from gymcore.models import CoachingRow
from gymcore.timeutil import iso_dt


def _record(row: CoachingRow) -> dict:
    """A version as the API and the CLI show it."""
    return {"cues": list(row.cues), "targets": dict(row.targets), "source": row.source, "note": row.note,
            "updated_at": iso_dt(row.created_at)}  # fmt: skip


async def put_coaching(db: Database, slug: str, body: CoachingIn) -> dict:
    """Store a new version of the exercise's coaching and return it. The slug must be in the exercises table."""
    row = CoachingRow(id=uuid.uuid4(), exercise_slug=slug, cues=list(body.cues), targets=body.targets_dict(),
                      source=body.source, note=body.note)  # fmt: skip
    async with db.sessions() as s, s.begin():
        s.add(row)
        await s.flush()
        await s.refresh(row)  # created_at: Postgres's now()
    return _record(row)


async def _current(db: Database, slug: str) -> CoachingRow | None:
    async with db.sessions() as s:
        return await s.scalar(select(CoachingRow).where(CoachingRow.exercise_slug == slug)
                              .order_by(CoachingRow.created_at.desc(), CoachingRow.seq.desc()).limit(1))  # fmt: skip


async def current_record(db: Database, slug: str) -> dict | None:
    """The exercise's current version, or None if it never had one."""
    row = await _current(db, slug)
    return None if row is None else _record(row)


async def current_records(db: Database) -> dict[str, dict]:
    """Every exercise's current version, by slug (DISTINCT ON the slug, newest first; the slug sorts descending so
    the index reads backwards. SQLAlchemy 2.1 spells it with postgresql.distinct_on: passing columns to .distinct()
    is deprecated)."""
    async with db.sessions() as s:
        rows = (await s.scalars(select(CoachingRow).ext(distinct_on(CoachingRow.exercise_slug))
                                .order_by(CoachingRow.exercise_slug.desc(), CoachingRow.created_at.desc(),
                                          CoachingRow.seq.desc()))).all()  # fmt: skip
    return {row.exercise_slug: _record(row) for row in rows}


async def coaching_history(db: Database, slug: str) -> list[dict]:
    """Every version of the exercise's coaching, newest first."""
    async with db.sessions() as s:
        rows = (await s.scalars(select(CoachingRow).where(CoachingRow.exercise_slug == slug)
                                .order_by(CoachingRow.created_at.desc(), CoachingRow.seq.desc()))).all()  # fmt: skip
    return [_record(row) for row in rows]


async def load_coaching(db: Database, slug: str) -> Coaching | None:
    """What the workout keeps on the exercise's block: None without a version, or when the current one has neither
    cues nor targets (an empty version clears an exercise's coaching)."""
    row = await _current(db, slug)
    if row is None or (not row.cues and not row.targets):
        return None
    return Coaching(tuple(row.cues), dict(row.targets))
