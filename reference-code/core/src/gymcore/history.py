"""Past workouts, and the health workout linked to each (spec §9, §10). Corrections are in edits.py."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import func, select

from gymcore.db import Database
from gymcore.models import BlockRow, ExerciseRow, RecordingRow, RepRow, SessionRow, SetRow
from gymcore.timeutil import iso_dt
from gymcore.workout import Conflict


def _session(row: SessionRow) -> dict:
    return {
        "id": str(row.id), "started_at": iso_dt(row.started_at), "ended_at": iso_dt(row.ended_at),
        "status": row.status, "ended_reason": row.ended_reason,
    }  # fmt: skip


def _set(row: SetRow) -> dict:
    return {
        "id": str(row.id), "position": row.position, "weight_kg": row.weight_kg, "weight_source": row.weight_source,
        "reps": row.reps, "partial_reps": row.partial_reps, "reps_by_side": row.reps_by_side,
        "reps_edited": row.reps_edited, "distance_m": row.distance_m, "duration_s": row.duration_s,
        "hr_start": row.hr_start, "hr_avg": row.hr_avg, "hr_max": row.hr_max,
        "started_at": iso_dt(row.started_at), "ended_at": iso_dt(row.ended_at),
    }  # fmt: skip


def _block(row: BlockRow) -> dict:
    return {
        "id": str(row.id), "exercise_slug": row.exercise_slug, "position": row.position,
        "started_at": iso_dt(row.started_at), "ended_at": iso_dt(row.ended_at),
    }  # fmt: skip


async def list_sessions(db: Database, limit: int = 20, before: datetime | None = None) -> list[dict]:
    async with db.sessions() as s:
        q = select(SessionRow).order_by(SessionRow.started_at.desc()).limit(limit)
        if before is not None:
            q = q.where(SessionRow.started_at < before)
        sessions = (await s.scalars(q)).all()
        ids = [x.id for x in sessions]
        rows = []
        if ids:
            rows = (await s.execute(
                select(BlockRow.session_id, BlockRow.exercise_slug, func.count(SetRow.id))
                .outerjoin(SetRow, SetRow.block_id == BlockRow.id)
                .where(BlockRow.session_id.in_(ids))
                .group_by(BlockRow.session_id, BlockRow.exercise_slug, BlockRow.position)
                .order_by(BlockRow.position)
            )).all()  # fmt: skip
    summary: dict[uuid.UUID, dict] = {}
    for sid, slug, n in rows:
        entry = summary.setdefault(sid, {"exercises": [], "sets": 0})
        if slug not in entry["exercises"]:
            entry["exercises"].append(slug)
        entry["sets"] += n
    return [{**_session(x), **summary.get(x.id, {"exercises": [], "sets": 0})} for x in sessions]


def _health_workout(sess: SessionRow) -> dict | None:
    if sess.health_provider is None:
        return None
    return {"provider": sess.health_provider, "id": sess.health_workout_id}


async def session_detail(db: Database, session_id: uuid.UUID) -> dict | None:
    async with db.sessions() as s:
        sess = await s.get(SessionRow, session_id)
        if sess is None:
            return None
        blocks = (await s.execute(
            select(BlockRow, ExerciseRow.name, ExerciseRow.sides, ExerciseRow.measure, ExerciseRow.views)
            .join(ExerciseRow, ExerciseRow.slug == BlockRow.exercise_slug)
            .where(BlockRow.session_id == session_id).order_by(BlockRow.position)
        )).all()  # fmt: skip
        block_ids = [b.id for b, *_ in blocks]
        sets = (await s.scalars(select(SetRow).where(SetRow.block_id.in_(block_ids))
                                .order_by(SetRow.position))).all() if block_ids else []  # fmt: skip
        set_ids = [x.id for x in sets]
        reps = (await s.scalars(select(RepRow).where(RepRow.set_id.in_(set_ids))
                                .order_by(RepRow.position))).all() if set_ids else []  # fmt: skip
        recs = []
        if set_ids:  # each camera's clip parts in order
            recs = (await s.scalars(select(RecordingRow).where(RecordingRow.set_id.in_(set_ids))
                                    .order_by(RecordingRow.camera, RecordingRow.part))).all()  # fmt: skip
    out_blocks = []
    for b, name, sides, measure, views in blocks:
        out_sets = []
        for x in (x for x in sets if x.block_id == b.id):
            out_sets.append({
                **_set(x),
                "rep_details": [{"position": r.position, "t_start": iso_dt(r.t_start), "t_far": iso_dt(r.t_far),
                                 "t_end": iso_dt(r.t_end), "side": r.side, "partial": bool(r.flags.get("partial"))}
                                for r in reps if r.set_id == x.id],
                "recordings": [{"id": str(r.id), "camera": r.camera, "part": r.part, "path": r.path,
                                "t_start": iso_dt(r.t_start),
                                "t_end": iso_dt(r.t_end), "deleted_at": iso_dt(r.deleted_at)}
                               for r in recs if r.set_id == x.id],
            })  # fmt: skip
        out_blocks.append({**_block(b), "exercise_name": name, "per_side": sides == "each", "measure": measure,
                           "manual": views is None, "sets": out_sets})  # fmt: skip
    return {**_session(sess), "health_workout": _health_workout(sess), "blocks": out_blocks}


async def link_health_workout(db: Database, session_id: uuid.UUID, provider: str, workout_id: str) -> dict | None:
    """Store the workout a health platform saved for a session (the Watch sends it after saving; spec 2026-12-03 §4).
    None for an unknown session. The same workout again is a no-op; a different one is a Conflict: one session, one
    workout. The row is locked so two clients racing cannot both win."""
    async with db.sessions() as s, s.begin():
        row = await s.get(SessionRow, session_id, with_for_update=True)
        if row is None:
            return None
        stored = (row.health_provider, row.health_workout_id)
        if row.health_provider is not None and stored != (provider, workout_id):
            raise Conflict(f"the session already has health workout {stored[0]}/{stored[1]}")
        row.health_provider, row.health_workout_id = provider, workout_id
        out = {"id": str(session_id), "health_workout": _health_workout(row)}
    return out
