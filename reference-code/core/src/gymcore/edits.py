"""Corrections to stored workouts (manual-exercises spec §3): change, delete and add sets, relabel blocks; and the
sets' heart rate from the workout's whole series (progress spec §2).

Each runs in one transaction and checks the numbers against the exercise's measure (reps, metres or seconds). The
service runs them under its lock (Core.edit) and, when the session is the one in progress, reloads the workout from
Postgres afterwards, so an edit never races a rep event. The set in progress, and its block, can't be edited.

Numbering: a set's position counts that exercise's sets in the session, across its blocks (the workout numbers a new
set len(today[slug]) + 1). After a delete, an add or a relabel, the exercises involved are numbered 1, 2, ... again in
block order; blocks are numbered again when one goes. Both in two passes: (block_id, position) and (session_id,
position) are unique."""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from gymcore.db import Database
from gymcore.exercises import ExerciseInfo
from gymcore.models import BlockRow, SessionRow, SetRow
from gymcore.timeutil import to_dt, to_t
from gymcore.workout import SIDES, Conflict, HeartRate, UnknownExercise, set_heart_rate

FINISH_FIRST = "Finish the set first: the set in progress can't be changed"
NUMBERS = {"reps": ("reps", "reps_by_side"), "distance": ("distance_m",), "time": ("duration_s",)}


class NotFound(Exception):
    """No such set, block or session (404)."""


@dataclass(frozen=True)
class Live:
    """What of the workout in progress an edit must leave alone: its open set, that set's block and exercise."""

    session_id: uuid.UUID | None = None
    open_set_id: uuid.UUID | None = None
    open_block_id: uuid.UUID | None = None
    open_slug: str | None = None


@dataclass(frozen=True)
class Edited:
    session_id: uuid.UUID
    clips: tuple[str, ...] = ()  # "<session>/<set>": folders under the recordings directory to delete


def _exercise(catalogue: dict[str, ExerciseInfo], slug: str) -> ExerciseInfo:
    return catalogue.get(slug) or ExerciseInfo(slug, slug)  # removed from exercises.yaml since: reps, as before


def columns(info: ExerciseInfo, values: dict) -> dict:
    """A set's numbers as given (any of reps, reps_by_side, distance_m, duration_s, weight_kg; ranges are the API's)
    checked against the exercise, as the columns to write. ValueError (422) for a number its measure does not take."""
    wrong = sorted(set(values) - {"weight_kg"} - set(NUMBERS[info.measure]))
    if wrong:
        raise ValueError(f"{info.name} is measured in {info.measure}: {', '.join(wrong)} does not apply")
    out: dict = {}
    if "reps_by_side" in values:
        by_side = values["reps_by_side"]
        if not info.per_side:
            raise ValueError(f"{info.name} is not counted per side: give reps")
        if not isinstance(by_side, dict) or set(by_side) != set(SIDES):
            raise ValueError("reps_by_side needs left and right")
        out["reps_by_side"] = {side: int(by_side[side]) for side in SIDES}
        out["reps"] = sum(out["reps_by_side"].values())
        if values.get("reps") is not None and values["reps"] != out["reps"]:
            raise ValueError("reps must be the sum of reps_by_side")
    elif "reps" in values:
        if info.per_side:
            raise ValueError(f"{info.name} is counted per side: give reps_by_side")
        if values["reps"] is None:
            raise ValueError("reps can't be empty")
        out["reps"] = int(values["reps"])
    for key in ("distance_m", "duration_s"):
        if key in values:
            if values[key] is None:
                raise ValueError(f"{key} can't be empty")
            out[key] = float(values[key])
    if "reps" in out:
        out["reps_edited"] = True
    if "weight_kg" in values:
        out["weight_kg"], out["weight_source"] = values["weight_kg"], "edit"
    return out


async def _set_and_block(s: AsyncSession, set_id: uuid.UUID) -> tuple[SetRow, BlockRow]:
    found = (await s.execute(
        select(SetRow, BlockRow).join(BlockRow, BlockRow.id == SetRow.block_id).where(SetRow.id == set_id)
        .with_for_update()
    )).first()  # fmt: skip
    if found is None:
        raise NotFound("no such set")
    return found[0], found[1]


async def _renumber_sets(s: AsyncSession, session_id: uuid.UUID, slug: str) -> None:
    rows = (await s.scalars(
        select(SetRow).join(BlockRow, BlockRow.id == SetRow.block_id)
        .where(BlockRow.session_id == session_id, BlockRow.exercise_slug == slug)
        .order_by(BlockRow.position, SetRow.position)
    )).all()  # fmt: skip
    for i, x in enumerate(rows):
        x.position = -(i + 1)
    await s.flush()
    for x in rows:
        x.position = -x.position
    await s.flush()


async def _renumber_blocks(s: AsyncSession, session_id: uuid.UUID) -> None:
    rows = (await s.scalars(select(BlockRow).where(BlockRow.session_id == session_id)
                            .order_by(BlockRow.position))).all()  # fmt: skip
    for i, b in enumerate(rows):
        b.position = -(i + 1)
    await s.flush()
    for b in rows:
        b.position = -b.position
    await s.flush()


async def patch_set(db: Database, catalogue: dict[str, ExerciseInfo], set_id: uuid.UUID, values: dict,
                    live: Live) -> Edited:  # fmt: skip
    if not values:
        raise ValueError("nothing to change")
    async with db.sessions() as s, s.begin():
        row, block = await _set_and_block(s, set_id)
        if row.id == live.open_set_id:
            raise Conflict(FINISH_FIRST)
        for key, value in columns(_exercise(catalogue, block.exercise_slug), values).items():
            setattr(row, key, value)
    return Edited(block.session_id)


async def delete_set(db: Database, catalogue: dict[str, ExerciseInfo], set_id: uuid.UUID, live: Live) -> Edited:
    """The set goes with its rep and recording rows (ON DELETE CASCADE); the caller deletes its clip folder. A block
    left with no sets goes too, unless it is the workout's current block (the exercise in progress)."""
    async with db.sessions() as s, s.begin():
        row, block = await _set_and_block(s, set_id)
        if row.id == live.open_set_id:
            raise Conflict(FINISH_FIRST)
        session_id, slug = block.session_id, block.exercise_slug
        await s.execute(delete(SetRow).where(SetRow.id == set_id))
        await _renumber_sets(s, session_id, slug)
        left = await s.scalar(select(func.count()).select_from(SetRow).where(SetRow.block_id == block.id))
        current = session_id == live.session_id and block.ended_at is None
        if left == 0 and not current:
            await s.execute(delete(BlockRow).where(BlockRow.id == block.id))
            await _renumber_blocks(s, session_id)
    return Edited(session_id, (f"{session_id}/{set_id}",))


async def add_set(db: Database, catalogue: dict[str, ExerciseInfo], session_id: uuid.UUID, slug: str, values: dict,
                  live: Live, now: float) -> Edited:  # fmt: skip
    """A set typed in afterwards (no video): into the session's last block of that exercise, else a new block at the
    end. Its start and end are `now`."""
    info = catalogue.get(slug)
    if info is None:
        raise UnknownExercise(slug)
    cols = columns(info, values)
    need = {"reps": "reps", "distance": "distance_m", "time": "duration_s"}[info.measure]
    if need not in cols:
        raise ValueError(f"{info.name} needs {'reps_by_side' if info.per_side and need == 'reps' else need}")
    async with db.sessions() as s, s.begin():
        if await s.get(SessionRow, session_id, with_for_update=True) is None:
            raise NotFound("no such session")
        if session_id == live.session_id and live.open_slug == slug:
            raise Conflict(FINISH_FIRST)
        blocks = (await s.scalars(select(BlockRow).where(BlockRow.session_id == session_id)
                                  .order_by(BlockRow.position))).all()  # fmt: skip
        mine = [b for b in blocks if b.exercise_slug == slug]
        t = to_dt(now)
        if mine:
            block_id = mine[-1].id
        else:
            block_id = uuid.uuid4()
            position = max((b.position for b in blocks), default=0) + 1
            s.add(BlockRow(id=block_id, session_id=session_id, exercise_slug=slug, position=position, started_at=t,
                           ended_at=t))  # fmt: skip
            await s.flush()
        last = await s.scalar(select(func.max(SetRow.position)).join(BlockRow, BlockRow.id == SetRow.block_id)
                              .where(BlockRow.session_id == session_id, BlockRow.exercise_slug == slug))  # fmt: skip
        s.add(SetRow(
            id=uuid.uuid4(), block_id=block_id, position=(last or 0) + 1, weight_kg=cols.get("weight_kg"),
            weight_source="edit", reps=cols.get("reps", 0), partial_reps=0, reps_by_side=cols.get("reps_by_side"),
            reps_edited=True, started_at=t, ended_at=t, distance_m=cols.get("distance_m"),
            duration_s=cols.get("duration_s"),
        ))  # fmt: skip
        await s.flush()
        await _renumber_sets(s, session_id, slug)
    return Edited(session_id)


async def relabel_block(db: Database, catalogue: dict[str, ExerciseInfo], block_id: uuid.UUID, slug: str,
                        live: Live) -> Edited:  # fmt: skip
    """The block's exercise becomes `slug`: one measured and counted the same way (per side or not). Its reps keep
    their form metrics; the new exercise's checks are not shown for them."""
    new = catalogue.get(slug)
    if new is None:
        raise UnknownExercise(slug)
    async with db.sessions() as s, s.begin():
        block = await s.get(BlockRow, block_id, with_for_update=True)
        if block is None:
            raise NotFound("no such block")
        if block.id == live.open_block_id:
            raise Conflict(FINISH_FIRST)
        old = _exercise(catalogue, block.exercise_slug)
        if (old.measure, old.per_side) != (new.measure, new.per_side):
            how = old.measure + (", per side" if old.per_side else "")
            raise ValueError(f"{old.name} can only become an exercise measured the same way ({how})")
        before, block.exercise_slug = block.exercise_slug, slug
        await s.flush()
        for x in {before, slug}:
            await _renumber_sets(s, block.session_id, x)
    return Edited(block.session_id)


async def put_heart_rate(db: Database, session_id: uuid.UUID, readings: tuple[HeartRate, ...]) -> Edited:
    """Every finished set's heart-rate numbers from the workout's whole series (sorted by t). A set with no reading in
    it keeps the numbers it has: a partial series erases nothing. The set in progress gets its own when it closes."""
    async with db.sessions() as s, s.begin():
        if await s.get(SessionRow, session_id) is None:
            raise NotFound("no such session")
        rows = (await s.scalars(select(SetRow).join(BlockRow, BlockRow.id == SetRow.block_id)
                                .where(BlockRow.session_id == session_id, SetRow.ended_at.is_not(None))
                                .with_for_update(of=SetRow))).all()  # fmt: skip
        for x in rows:
            numbers = set_heart_rate(readings, to_t(x.started_at), to_t(x.ended_at))
            if numbers[1] is not None:
                x.hr_start, x.hr_avg, x.hr_max = numbers
    return Edited(session_id)
