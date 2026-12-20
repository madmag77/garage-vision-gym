"""Persistence: the workout's database effects (one transaction per batch) and what the workout reads back."""

from __future__ import annotations

import logging
import uuid

from sqlalchemy import delete, func, insert, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from gymcore.coaching_store import load_coaching
from gymcore.db import Database
from gymcore.effects import (
    BlockClosed,
    BlockOpened,
    JobQueued,
    RecordingSaved,
    RepAdded,
    SessionClosed,
    SessionOpened,
    SetClosed,
    SetDiscarded,
    SetOpened,
    SetVisionReset,
    SetWeight,
)
from gymcore.exercises import ExerciseInfo
from gymcore.models import BlockRow, ExerciseRow, JobRow, RecordingRow, RepRow, SessionRow, SetRow
from gymcore.timeutil import iso_dt, to_dt, to_t
from gymcore.workout import SIDES, Block, LastSession, PastSet, Restored, SetRec

log = logging.getLogger(__name__)


async def sync_exercises(db: Database, catalogue: dict[str, ExerciseInfo]) -> None:
    async with db.sessions() as s, s.begin():
        for ex in catalogue.values():
            values = {"slug": ex.slug, "name": ex.name, "category": ex.category, "views": ex.views, "sides": ex.sides,
                      "counter_config": ex.config, "measure": ex.measure}  # fmt: skip
            stmt = pg_insert(ExerciseRow).values(**values)
            await s.execute(stmt.on_conflict_do_update(
                index_elements=["slug"], set_={k: stmt.excluded[k] for k in values if k != "slug"},
            ))  # fmt: skip


async def apply(db: Database, effects: list, fast: bool = False) -> None:
    """Save effects in one transaction. fast: don't wait for the disk on commit (rep events; Decision 12)."""
    async with db.sessions() as s, s.begin():
        if fast:
            await s.execute(text("SET LOCAL synchronous_commit TO OFF"))
        for e in effects:
            await _apply(s, e)


async def probe_write(db: Database) -> None:
    """Prove Postgres accepts a write again, leaving nothing behind: insert a session row and roll it back. SELECT 1
    proves nothing here (a server that refuses writes still answers reads), nor does an UPDATE that matches no row (it
    writes nothing). It does NOT prove the disk has room: the row usually fits in a page the table already has, so on
    a full disk (53100) the probe can pass while a save that needs a new page still fails. That is harmless: the next
    failed save of a step that retries (vision's resends, the ticker) sets save_failed again at once, so the bar
    clears only for a moment. The row is "ended", so an open session does not clash with it (sessions_one_open)."""
    async with db.sessions() as s:
        await s.execute(insert(SessionRow).values(id=uuid.uuid4(), started_at=func.now(), status="ended"))
        await s.rollback()


async def _apply(s: AsyncSession, e) -> None:
    match e:
        case SessionOpened():
            await s.execute(insert(SessionRow).values(id=e.session_id, started_at=to_dt(e.t), status="open"))
        case SessionClosed():
            await s.execute(update(SessionRow).where(SessionRow.id == e.session_id).values(
                ended_at=to_dt(e.t), closed_at=to_dt(e.closed_t), status="ended", ended_reason=e.reason))  # fmt: skip
        case BlockOpened():
            await s.execute(insert(BlockRow).values(id=e.block_id, session_id=e.session_id, exercise_slug=e.slug,
                                                    position=e.position, started_at=to_dt(e.t)))  # fmt: skip
        case BlockClosed():
            await s.execute(update(BlockRow).where(BlockRow.id == e.block_id).values(ended_at=to_dt(e.t)))
        case SetOpened():
            await s.execute(insert(SetRow).values(
                id=e.set_id, block_id=e.block_id, position=e.position, weight_kg=e.weight_kg,
                weight_source=e.weight_source, reps=0, partial_reps=0, started_at=to_dt(e.t)))  # fmt: skip
        case SetWeight():
            await s.execute(update(SetRow).where(SetRow.id == e.set_id).values(
                weight_kg=e.weight_kg, weight_source=e.weight_source))  # fmt: skip
        case RepAdded():
            flags = {"source": e.source} | ({"partial": True} if e.partial else {})
            await s.execute(insert(RepRow).values(
                id=e.rep_id, set_id=e.set_id, position=e.position, t_start=to_dt(e.t_start),
                t_far=None if e.t_far is None else to_dt(e.t_far), t_end=to_dt(e.t_end), side=e.side,
                flags=flags, metrics=dict(e.metrics)))  # fmt: skip
            vision = {}
            if e.vision_set is not None and e.vision_counts is not None:
                vision = {"vision_set": e.vision_set, "vision_count": e.vision_counts[0],
                          "vision_partial_count": e.vision_counts[1]}  # fmt: skip
            await s.execute(update(SetRow).where(SetRow.id == e.set_id).values(
                reps=e.set_reps, partial_reps=e.set_partial, reps_by_side=e.set_by_side, **vision))  # fmt: skip
        case SetVisionReset():
            await s.execute(update(SetRow).where(SetRow.id == e.set_id).values(
                vision_set=None, vision_count=None, vision_partial_count=None))  # fmt: skip
        case SetClosed():
            await s.execute(update(SetRow).where(SetRow.id == e.set_id).values(
                ended_at=to_dt(e.t), reps=e.reps, partial_reps=e.partial_reps, reps_by_side=e.reps_by_side,
                distance_m=e.distance_m, duration_s=e.duration_s, hr_start=e.hr_start, hr_avg=e.hr_avg,
                hr_max=e.hr_max))  # fmt: skip
        case SetDiscarded():
            await s.execute(delete(SetRow).where(SetRow.id == e.set_id))
        case RecordingSaved():
            if await s.scalar(select(SetRow.id).where(SetRow.id == e.set_id)) is None:
                return  # the set was discarded meanwhile
            stmt = pg_insert(RecordingRow).values(
                id=uuid.uuid4(), set_id=e.set_id, camera=e.camera, part=e.part, path=e.path, t_start=to_dt(e.t_start),
                t_end=to_dt(e.t_end))  # fmt: skip
            await s.execute(stmt.on_conflict_do_update(
                index_elements=["set_id", "camera", "part"],
                set_={"path": stmt.excluded.path, "t_start": stmt.excluded.t_start, "t_end": stmt.excluded.t_end,
                      "deleted_at": None},
            ))  # fmt: skip
        case JobQueued():
            await s.execute(insert(JobRow).values(kind=e.kind, session_id=e.session_id, status="queued"))
        case _:
            raise TypeError(f"not a database effect: {e!r}")


def _info(catalogue: dict[str, ExerciseInfo], slug: str) -> ExerciseInfo:
    return catalogue.get(slug) or ExerciseInfo(slug, slug)  # removed from exercises.yaml since


def _counts(row: SetRow, reps: list, info: ExerciseInfo) -> tuple[int, int, dict[str, int] | None]:
    """A set's (reps, partial_reps, reps_by_side) as its rep rows count them, which is what the workout goes on from.
    They are the set row's, which each rep's transaction updates with its row; an edited set, and a manual exercise's
    set (no rep rows), keep the row's."""
    stored = dict(row.reps_by_side) if row.reps_by_side is not None else None
    if stored is None and info.per_side:
        stored = {side: 0 for side in SIDES}
    if row.reps_edited or not info.counted:  # typed in: a manual set has no rep rows to count
        return row.reps, row.partial_reps, stored
    full = [r for r in reps if not (r.flags or {}).get("partial")]
    partial = len(reps) - len(full)
    by_side = None if stored is None else {side: sum(1 for r in full if r.side == side) for side in stored}
    if (len(full), partial, by_side) != (row.reps, row.partial_reps, stored):
        log.warning("set %s: the set row says %s reps (%s partial) but has %s rep rows (%s partial): going on from "
                    "the rows", row.id, row.reps, row.partial_reps, len(reps), partial)  # fmt: skip
    return len(full), partial, by_side


async def load_open(db: Database, catalogue: dict[str, ExerciseInfo]) -> Restored | None:
    async with db.sessions() as s:
        sess = await s.scalar(select(SessionRow).where(SessionRow.status == "open"))
        if sess is None:
            return None
        blocks = (await s.scalars(select(BlockRow).where(BlockRow.session_id == sess.id)
                                  .order_by(BlockRow.position))).all()  # fmt: skip
        block_ids = [b.id for b in blocks]
        sets = []
        if block_ids:
            sets = (await s.scalars(select(SetRow).where(SetRow.block_id.in_(block_ids))
                                    .order_by(SetRow.position))).all()  # fmt: skip
        reps = []
        if sets:
            reps = (await s.execute(select(RepRow.set_id, RepRow.position, RepRow.t_end, RepRow.side, RepRow.flags,
                                           RepRow.metrics)
                                    .where(RepRow.set_id.in_([x.id for x in sets])))).all()  # fmt: skip
    today: dict[str, list[SetRec]] = {}
    times = [to_t(sess.started_at)]
    current = open_set = rest_since = last_closed = None
    for b in blocks:
        info = _info(catalogue, b.exercise_slug)
        block = Block(b.id, info, b.position, to_t(b.started_at))
        times.append(block.started_t)
        block_last = None  # this block's last closed set (sets come in position order)
        for row in (x for x in sets if x.block_id == b.id):
            rows = [r for r in reps if r.set_id == row.id]
            last = max((r.t_end for r in rows), default=None)
            full, partial, by_side = _counts(row, rows, info)
            counts = None
            if row.vision_count is not None and row.vision_partial_count is not None:
                counts = (row.vision_count, row.vision_partial_count)
            judged = [dict(r.metrics or {}) for r in sorted(rows, key=lambda r: r.position)
                      if not (r.flags or {}).get("partial")]  # fmt: skip
            rec = SetRec(
                id=row.id, position=row.position, weight_kg=row.weight_kg, weight_source=row.weight_source,
                started_t=to_t(row.started_at), reps=full, partial_reps=partial, by_side=by_side,
                last_t=to_t(last) if last is not None else to_t(row.started_at),
                n_events=max((r.position for r in rows), default=0),
                ended_t=to_t(row.ended_at) if row.ended_at is not None else None, vision_set=row.vision_set,
                vision_counts=counts, clip=f"{sess.id}/{row.id}", judged=judged, distance_m=row.distance_m,
                duration_s=row.duration_s, hr_start=row.hr_start, hr_avg=row.hr_avg, hr_max=row.hr_max,
            )  # fmt: skip
            times.append(rec.last_t)
            if rec.ended_t is None:
                open_set = rec
            else:
                today.setdefault(info.slug, []).append(rec)
                block_last = rec
                rest_since = rec.ended_t if rest_since is None else max(rest_since, rec.ended_t)
        if b.ended_at is None:
            current, last_closed = block, block_last
    if open_set is not None:
        open_set.rest_before = rest_since
    recent = await load_recent_sessions(db, current.exercise.slug, exclude=sess.id) if current is not None else ()
    if current is not None:
        current.coaching = await load_coaching(db, current.exercise.slug)
    return Restored(
        session_id=sess.id, started_t=to_t(sess.started_at), n_blocks=len(blocks), block=current, open_set=open_set,
        today=today, last_session=recent[0] if recent else None, last_activity=max(times),
        rest_since=None if open_set else rest_since, last_closed=last_closed, earlier_sessions=tuple(recent[1:]),
    )  # fmt: skip


async def load_last_session(db: Database, slug: str, exclude: uuid.UUID | None) -> LastSession | None:
    """The exercise's closed sets in the most recent session (other than `exclude`) that has any."""
    recent = await load_recent_sessions(db, slug, exclude, n=1)
    return recent[0] if recent else None


async def load_recent_sessions(db: Database, slug: str, exclude: uuid.UUID | None,
                               n: int = 3) -> tuple[LastSession, ...]:  # fmt: skip
    """The exercise's closed sets in each of the `n` most recent sessions (other than `exclude`) that have any, newest
    first: the dashboard shows them side by side (`last_session`, `earlier_sessions`)."""
    async with db.sessions() as s:
        q = (
            select(SessionRow.id, SessionRow.started_at)
            .join(BlockRow, BlockRow.session_id == SessionRow.id)
            .join(SetRow, SetRow.block_id == BlockRow.id)
            .where(BlockRow.exercise_slug == slug, SetRow.ended_at.is_not(None))
        )
        if exclude is not None:
            q = q.where(SessionRow.id != exclude)
        found = (await s.execute(q.group_by(SessionRow.id, SessionRow.started_at)
                                 .order_by(SessionRow.started_at.desc()).limit(n))).all()  # fmt: skip
        out = []
        for session_id, started_at in found:
            rows = (await s.execute(
                select(SetRow.weight_kg, SetRow.reps, SetRow.reps_by_side, SetRow.distance_m, SetRow.duration_s)
                .join(BlockRow, SetRow.block_id == BlockRow.id)
                .where(BlockRow.session_id == session_id, BlockRow.exercise_slug == slug, SetRow.ended_at.is_not(None))
                .order_by(BlockRow.position, SetRow.position)
            )).all()  # fmt: skip
            sets = tuple(PastSet(i + 1, kg, reps, dict(by_side) if by_side else None, distance, duration)
                         for i, (kg, reps, by_side, distance, duration) in enumerate(rows))  # fmt: skip
            out.append(LastSession(to_t(started_at), sets))
    return tuple(out)


async def load_recently_ended(db: Database, since: float) -> dict | None:
    """The session ended most recently if core ended it at `since` or later (closed_at: a timed-out session's ended_at
    is its last activity, long before), as Core.end_session's `ended_session`."""
    async with db.sessions() as s:
        recent = (SessionRow.status == "ended") & (SessionRow.closed_at >= to_dt(since))
        row = await s.scalar(select(SessionRow).where(recent).order_by(SessionRow.closed_at.desc()).limit(1))
    if row is None:
        return None
    return {"id": str(row.id), "started_at": iso_dt(row.started_at), "ended_at": iso_dt(row.ended_at),
            "ended_reason": row.ended_reason}  # fmt: skip
