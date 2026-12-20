"""Progress over every stored workout (progress spec §1): the days trained, the exercises done, one exercise's
numbers workout by workout with its records, and the sets that work each muscle (muscle-sets spec). Worked out from the
sets on each request, so a correction shows at once; the set in progress is left out."""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy import func, select

from gymcore.coaching_store import current_record
from gymcore.db import Database
from gymcore.exercises import ExerciseInfo
from gymcore.guides import guide
from gymcore.models import BlockRow, SessionRow, SetRow
from gymcore.timeutil import iso, iso_dt, to_t

E1RM_MAX_REPS = 12  # longer sets say little about a one rep max
WARM_UP_BELOW = 0.8  # of the day's heaviest: a lighter set before the first that reaches it is a warm-up
METRICS = ("weight_kg", "e1rm_kg", "set_volume_kg", "volume_kg", "reps", "distance_m", "duration_s")


@dataclass(frozen=True)
class Done:
    """A finished set and the workout it belongs to (its start, Unix seconds)."""

    session_id: uuid.UUID
    at: float
    weight_kg: float | None
    reps: int
    reps_by_side: dict | None = None
    distance_m: float | None = None
    duration_s: float | None = None


def e1rm(kg: float, reps: int) -> float | None:
    """The estimated one rep max (Epley); a single is itself. None for a set it can't be told from."""
    if not 1 <= reps <= E1RM_MAX_REPS:
        return None
    return kg if reps == 1 else kg * (1 + reps / 30)


def metrics_of(category: str, measure: str) -> tuple[str, ...]:
    """What an exercise can show, the first one first. A bodyweight exercise's weight is added weight: a volume or a one
    rep max of it would leave the body out."""
    if measure == "distance":
        return "distance_m", "weight_kg"
    if measure == "time":
        return "duration_s", "weight_kg"
    if category == "bodyweight":
        return "reps", "weight_kg"
    return "weight_kg", "e1rm_kg", "set_volume_kg", "volume_kg"


def _values(d: Done, measure: str) -> dict[str, float]:
    """One set's value for every metric it has."""
    number = {"reps": d.reps, "distance": d.distance_m, "time": d.duration_s}[measure]
    if not number:
        return {}
    out: dict[str, float] = {{"reps": "reps", "distance": "distance_m", "time": "duration_s"}[measure]: number}
    if d.weight_kg:
        out["weight_kg"] = d.weight_kg
        if measure == "reps":
            out["set_volume_kg"] = out["volume_kg"] = d.weight_kg * d.reps
            # a one-arm set's reps are both arms' together
            best = e1rm(d.weight_kg, max(d.reps_by_side.values()) if d.reps_by_side else d.reps)
            if best is not None:
                out["e1rm_kg"] = best
    return out


def _round(value: float) -> float:
    rounded = round(value, 1)
    return int(rounded) if rounded == int(rounded) else rounded


def exercise_progress(sets: list[Done], category: str, measure: str) -> tuple[list[str], list[dict], list[dict]]:
    """(metrics, points, records) from an exercise's sets, the oldest workout first. A workout's value is its best set's
    (volume_kg: all its sets' sum). A record is the best point's; the first workout to reach it holds it."""
    offered = metrics_of(category, measure)
    points: dict[uuid.UUID, dict] = {}
    best: dict[tuple[uuid.UUID, str], Done] = {}  # the set a workout's value comes from
    for d in sets:
        values = {k: v for k, v in _values(d, measure).items() if k in offered}
        if not values:
            continue
        point = points.setdefault(d.session_id, {"at": d.at, **dict.fromkeys(offered)})
        for key, value in values.items():
            before = point[key]
            if key == "volume_kg":
                point[key] = (before or 0) + value
            elif before is None or value > before:
                point[key], best[d.session_id, key] = value, d
    metrics = [m for m in offered if any(p[m] is not None for p in points.values())]
    records = []
    for m in metrics:
        sid, point = max(((s, p) for s, p in points.items() if p[m] is not None), key=lambda x: x[1][m])
        held = best.get((sid, m))  # None for volume_kg: the workout's, not a set's
        records.append({
            "metric": m, "value": _round(point[m]), "session_id": str(sid), "at": iso(point["at"]),
            "weight_kg": held.weight_kg if held else None, "reps": held.reps if held else None,
        })  # fmt: skip
    out = [
        {"session_id": str(sid), "at": iso(p["at"]), **{m: None if p[m] is None else _round(p[m]) for m in offered}}
        for sid, p in points.items()
    ]
    return metrics, out, records


def work_sets(sets: list[Done], category: str, measure: str) -> int:
    """How many of one workout's sets of an exercise, in order, count for its muscles: those with a number, without
    the warm-ups before the first that reaches WARM_UP_BELOW of the heaviest (bodyweight exercises have none)."""
    done = [d for d in sets if _values(d, measure)]
    if category == "bodyweight":
        return len(done)
    weights = [d.weight_kg or 0 for d in done]
    heavy = WARM_UP_BELOW * max(weights, default=0) - 1e-6  # 80% itself reaches it, whatever the float says
    return len(done) - next((i for i, kg in enumerate(weights) if kg >= heavy), 0)


def _info(ex: ExerciseInfo) -> dict:
    return {
        "slug": ex.slug, "name": ex.name, "category": ex.category, "per_side": ex.per_side, "measure": ex.measure,
    }  # fmt: skip


async def days(db: Database) -> list[dict]:
    """Every workout with a finished set, newest first: the client marks its own local days."""
    async with db.sessions() as s:
        rows = (await s.execute(
            select(SessionRow.id, SessionRow.started_at, func.count(SetRow.id))
            .join(BlockRow, BlockRow.session_id == SessionRow.id).join(SetRow, SetRow.block_id == BlockRow.id)
            .where(SetRow.ended_at.is_not(None))
            .group_by(SessionRow.id).order_by(SessionRow.started_at.desc())
        )).all()  # fmt: skip
    return [{"session_id": str(sid), "started_at": iso_dt(at), "sets": n} for sid, at, n in rows]


async def exercises(db: Database, catalogue: dict[str, ExerciseInfo]) -> list[dict]:
    """The exercises with finished sets, the latest trained first."""
    async with db.sessions() as s:
        last = func.max(SessionRow.started_at)
        rows = (await s.execute(
            select(BlockRow.exercise_slug, func.count(SessionRow.id.distinct()), last)
            .join(SessionRow, SessionRow.id == BlockRow.session_id).join(SetRow, SetRow.block_id == BlockRow.id)
            .where(SetRow.ended_at.is_not(None))
            .group_by(BlockRow.exercise_slug).order_by(last.desc(), BlockRow.exercise_slug)
        )).all()  # fmt: skip
    return [
        {**_info(catalogue.get(slug) or ExerciseInfo(slug, slug)), "sessions": n, "last_at": iso_dt(at)}
        for slug, n, at in rows
    ]


async def exercise(db: Database, ex: ExerciseInfo) -> dict:
    async with db.sessions() as s:
        rows = (await s.execute(
            select(SessionRow.id, SessionRow.started_at, SetRow)
            .join(BlockRow, BlockRow.session_id == SessionRow.id).join(SetRow, SetRow.block_id == BlockRow.id)
            .where(BlockRow.exercise_slug == ex.slug, SetRow.ended_at.is_not(None))
            .order_by(SessionRow.started_at, SessionRow.id, BlockRow.position, SetRow.position)
        )).all()  # fmt: skip
    sets = [Done(sid, to_t(at), x.weight_kg, x.reps, x.reps_by_side, x.distance_m, x.duration_s) for sid, at, x in rows]
    metrics, points, records = exercise_progress(sets, ex.category, ex.measure)
    how, coaching = guide(ex.slug), await current_record(db, ex.slug)
    return {**_info(ex), "primary": list(how.primary), "secondary": list(how.secondary), "guide": list(how.steps),
            "cues": coaching["cues"] if coaching else [], "sessions": len(points),
            "last_at": points[-1]["at"] if points else None, "metrics": metrics, "points": points,
            "records": records}  # fmt: skip


async def muscles(db: Database, catalogue: dict[str, ExerciseInfo]) -> dict:
    """Every workout's counted sets by exercise, the oldest first, and those exercises' muscles. The client adds them up
    by its own weeks: 1 for a main muscle, a half for a helping one."""
    async with db.sessions() as s:
        rows = (await s.execute(
            select(SessionRow.id, SessionRow.started_at, BlockRow.exercise_slug, SetRow)
            .join(BlockRow, BlockRow.session_id == SessionRow.id).join(SetRow, SetRow.block_id == BlockRow.id)
            .where(SetRow.ended_at.is_not(None))
            .order_by(SessionRow.started_at, SessionRow.id, BlockRow.position, SetRow.position)
        )).all()  # fmt: skip
    done: dict[uuid.UUID, dict[str, list[Done]]] = {}
    started = {}
    for sid, at, slug, x in rows:
        if slug in catalogue and guide(slug).primary:
            started[sid] = at
            done.setdefault(sid, {}).setdefault(slug, []).append(
                Done(sid, to_t(at), x.weight_kg, x.reps, x.reps_by_side, x.distance_m, x.duration_s))  # fmt: skip
    workouts = []
    for sid, by_slug in done.items():
        counts = {k: work_sets(v, catalogue[k].category, catalogue[k].measure) for k, v in by_slug.items()}
        counts = {k: n for k, n in counts.items() if n}
        if counts:
            workouts.append({"session_id": str(sid), "started_at": iso_dt(started[sid]), "sets": counts})
    used = sorted({k for w in workouts for k in w["sets"]})
    return {
        "exercises": {k: {"name": catalogue[k].name, "primary": list(guide(k).primary),
                          "secondary": list(guide(k).secondary)} for k in used},
        "workouts": workouts,
    }  # fmt: skip
