"""A one-off import of Hevy's CSV exports (docs/superpowers/specs/2026-12-10-hevy-import-and-backup-design.md).

workout_data.csv: one row per set, times as Europe/London wall-clock text ("8 Dec 2026, 12:16"). Each Hevy workout
becomes an ended session (source 'hevy'), unless a Spotter session overlaps it: then Spotter's sets stay and only the
exercises Spotter didn't record that day are added to it (§3). measurement_data.csv: body weight and fat by date.
Ids are UUIDv5 values from the Hevy data, so a second run adds nothing; everything goes in one transaction."""

from __future__ import annotations

import csv
import io
import uuid
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from gymcore.db import Database
from gymcore.models import BlockRow, BodyMeasurementRow, SessionRow, SetRow

LONDON = ZoneInfo("Europe/London")
NAMESPACE = uuid.UUID("5d0f1c39-3b8e-4c43-9a55-2f1f0c5a9e61")  # this importer's: ids from Hevy's data
OVERLAP = timedelta(minutes=30)  # a Spotter session this close to a Hevy workout is the same workout (§3)

WORKOUT_COLUMNS = ("title", "start_time", "end_time", "exercise_title", "set_index", "weight_kg", "reps",
                   "distance_km", "duration_seconds")  # fmt: skip
MEASUREMENT_COLUMNS = ("date", "weight_kg", "fat_percent")

# Hevy's exercise title -> Spotter's slug (§2): the first 14 are exercises Spotter has, the rest history-only ones
# (history_exercises.yaml). A title not here stops the import.
SLUGS = {
    "Deadlift (Barbell)": "deadlift",
    "Squat (Barbell)": "squat",
    "Bench Press (Barbell)": "bench_press",
    "Overhead Press (Barbell)": "overhead_press",
    "Romanian Deadlift (Barbell)": "romanian_deadlift",
    "Dumbbell Row": "dumbbell_row",
    "Chest Fly (Dumbbell)": "chest_fly",
    "Concentration Curl": "curl",
    "Farmers Walk": "farmers_walk",  # Hevy's weight is already the total in both hands
    "Dead Bug": "dead_bug",
    "Dragon Flag": "dragon_flag",
    "Side Plank": "side_plank",
    "Pull Up": "pullup",
    "Pull Up (Weighted)": "pullup",  # the weight is the added weight, as Spotter records it
    "Single Arm Landmine Press (Barbell)": "single_arm_landmine_press",
    "Single Leg Romanian Deadlift (Dumbbell)": "single_leg_rdl",
    "Leg Press Horizontal (Machine)": "leg_press",
    "Chest Dip": "dip",
    "Chest Dip (Weighted)": "dip",
    "Single Leg Standing Calf Raise": "single_leg_calf_raise",
    "Plank": "plank",
    "Bulgarian Split Squat": "bulgarian_split_squat",
    "Rowing Machine": "rowing_machine",
    "Hanging Knee Raise": "hanging_knee_raise",
    "Overhead Press (Dumbbell)": "dumbbell_overhead_press",
    "Shoulder Press (Dumbbell)": "dumbbell_shoulder_press",
    "Rack Pull": "rack_pull",
    "Landmine 180": "landmine_180",
    "Landmine Squat and Press": "landmine_squat_and_press",
    "Lateral Raise (Dumbbell)": "lateral_raise",
    "Crow On Gravity Bars": "crow_gravity_bars",
    "Bent Over Row (Dumbbell)": "dumbbell_bent_over_row",
    "Floor Press (Dumbbell)": "dumbbell_floor_press",
    "Lateral Lunge": "lateral_lunge",
    "Bench Press (Dumbbell)": "dumbbell_bench_press",
    "Hollow Rock": "hollow_rock",
    "Bent Over Row (Barbell)": "barbell_bent_over_row",
    "Squat (Bodyweight)": "bodyweight_squat",
    "Cycling": "cycling",
    "Warm Up": "warm_up",
}


class HevyFormatError(ValueError):
    """The export can't be imported as it is (a missing column, an unknown exercise, a bad number or time)."""


@dataclass(frozen=True)
class HevySet:
    index: int
    weight_kg: float | None
    reps: int
    distance_m: float | None
    duration_s: float | None
    reps_by_side: dict[str, int] | None = None  # a paired one-arm set's {"left": n, "right": m} (pair_sides)


@dataclass
class HevyExercise:
    title: str
    slug: str
    sets: list[HevySet] = field(default_factory=list)


@dataclass
class HevyWorkout:
    title: str
    start: datetime  # UTC
    end: datetime
    exercises: list[HevyExercise] = field(default_factory=list)

    @property
    def key(self) -> str:
        return f"hevy|{self.start.isoformat()}|{self.title}"


@dataclass(frozen=True)
class Measurement:
    at: datetime  # UTC
    weight_kg: float | None
    fat_percent: float | None


@dataclass(frozen=True)
class SpotterSession:
    """A session core ran, as the overlap rule sees it: its times, the exercises with sets in it (imported ones
    left out) and its last block position."""

    id: uuid.UUID
    start: datetime
    end: datetime
    slugs: frozenset[str]
    n_sets: int
    last_position: int


@dataclass
class Plan:
    """What the import writes: Hevy workouts as new sessions, and blocks added to Spotter sessions (§3)."""

    new: list[HevyWorkout] = field(default_factory=list)
    added: list[tuple[SpotterSession, HevyWorkout, list[HevyExercise]]] = field(default_factory=list)
    skipped: list[tuple[SpotterSession, HevyWorkout, list[HevyExercise]]] = field(default_factory=list)


def local_time(text: str) -> datetime:
    """Hevy's "8 Dec 2026, 12:16", London wall-clock time, as UTC."""
    try:
        naive = datetime.strptime(text.strip(), "%d %b %Y, %H:%M")
    except ValueError as exc:
        raise HevyFormatError(f"not a Hevy time: {text!r}") from exc
    return naive.replace(tzinfo=LONDON).astimezone(ZoneInfo("UTC"))


def _number(row: dict, key: str, line: int) -> float | None:
    text = (row.get(key) or "").strip()
    if not text:
        return None
    try:
        return float(text)
    except ValueError as exc:
        raise HevyFormatError(f"line {line}: {key} is not a number: {text!r}") from exc


def _rows(text: str, columns: tuple[str, ...], what: str) -> list[dict]:
    reader = csv.DictReader(io.StringIO(text.lstrip("﻿")))
    missing = [c for c in columns if c not in (reader.fieldnames or [])]
    if missing:
        raise HevyFormatError(f"{what}: missing column(s) {', '.join(missing)}")
    return list(reader)


def parse_workouts(text: str) -> list[HevyWorkout]:
    """workout_data.csv's rows as workouts in file order, each exercise a run of rows with the same title."""
    unknown = Counter()
    workouts: dict[tuple[str, str, str], HevyWorkout] = {}
    for line, row in enumerate(_rows(text, WORKOUT_COLUMNS, "workout_data.csv"), start=2):
        title = row["exercise_title"].strip()
        slug = SLUGS.get(title)
        if slug is None:
            unknown[title] += 1
            continue
        key = (row["title"], row["start_time"], row["end_time"])
        w = workouts.get(key)
        if w is None:
            w = workouts[key] = HevyWorkout(row["title"].strip(), local_time(row["start_time"]),
                                            local_time(row["end_time"]))  # fmt: skip
        if not w.exercises or w.exercises[-1].title != title:
            w.exercises.append(HevyExercise(title, slug))
        km, reps = _number(row, "distance_km", line), _number(row, "reps", line)
        index = _number(row, "set_index", line)
        w.exercises[-1].sets.append(HevySet(
            index=int(index) if index is not None else len(w.exercises[-1].sets),
            weight_kg=_number(row, "weight_kg", line), reps=int(reps) if reps is not None else 0,
            distance_m=None if km is None else round(km * 1000, 1), duration_s=_number(row, "duration_seconds", line),
        ))  # fmt: skip
    if unknown:
        names = ", ".join(f"{t!r} ({n} sets)" for t, n in sorted(unknown.items()))
        raise HevyFormatError(f"exercises with no Spotter slug (add them to hevy.SLUGS): {names}")
    return list(workouts.values())


def pair_sides(workouts: list[HevyWorkout], per_side: set[str]) -> int:
    """Hevy logs one-arm work as a set per arm, Spotter as one set with both arms' reps (L 7 / R 7; `sides: each`):
    an exercise in `per_side` has its sets paired in order, 1+2, 3+4, ... (Hevy doesn't say which arm went first:
    the first is taken as left), reps the sum, the first set's weight. A last odd set stays a one-arm set. In place;
    returns how many pairs had different weights (the first one's is kept)."""
    differing = 0
    for w in workouts:
        for e in w.exercises:
            if e.slug not in per_side:
                continue
            paired = []
            for i in range(0, len(e.sets) - 1, 2):
                a, b = e.sets[i], e.sets[i + 1]
                differing += a.weight_kg != b.weight_kg
                paired.append(HevySet(len(paired), a.weight_kg, a.reps + b.reps, a.distance_m, a.duration_s,
                                      {"left": a.reps, "right": b.reps}))  # fmt: skip
            if len(e.sets) % 2:
                last = e.sets[-1]
                paired.append(HevySet(len(paired), last.weight_kg, last.reps, last.distance_m, last.duration_s))
            e.sets = paired
    return differing


def parse_measurements(text: str) -> list[Measurement]:
    out = []
    for line, row in enumerate(_rows(text, MEASUREMENT_COLUMNS, "measurement_data.csv"), start=2):
        weight, fat = _number(row, "weight_kg", line), _number(row, "fat_percent", line)
        if weight is None and fat is None:
            continue
        out.append(Measurement(local_time(row["date"]), weight, fat))
    return out


def plan(workouts: list[HevyWorkout], spotter: list[SpotterSession]) -> Plan:
    """The overlap rule (§3): a Hevy workout overlapping Spotter sessions adds only the exercises none of them has
    sets of, to the one with the most sets; any other workout becomes a session of its own."""
    out = Plan()
    for w in workouts:
        near = [s for s in spotter if s.n_sets > 0 and s.start <= w.end + OVERLAP and s.end >= w.start - OVERLAP]
        if not near:
            out.new.append(w)
            continue
        host = max(near, key=lambda s: (s.n_sets, -abs((s.start - w.start).total_seconds())))
        has = frozenset().union(*(s.slugs for s in near))
        missing = [e for e in w.exercises if e.slug not in has]
        dropped = [e for e in w.exercises if e.slug in has]
        if missing:
            out.added.append((host, w, missing))
        if dropped:
            out.skipped.append((host, w, dropped))
    return out


def _id(*parts: object) -> uuid.UUID:
    return uuid.uuid5(NAMESPACE, "|".join(str(p) for p in parts))


def _set_rows(block_id: uuid.UUID, key: str, exercise: HevyExercise, at: datetime) -> list[dict]:
    return [
        {"id": _id(key, "set", i), "block_id": block_id, "position": i, "weight_kg": s.weight_kg,
         "weight_source": "import", "reps": s.reps, "reps_by_side": s.reps_by_side, "partial_reps": 0,
         "distance_m": s.distance_m,
         "duration_s": s.duration_s, "started_at": at, "ended_at": at}
        for i, s in enumerate(exercise.sets, start=1)
    ]  # fmt: skip


def rows(p: Plan) -> tuple[list[dict], list[dict], list[dict]]:
    """The plan as rows to insert: sessions, blocks, sets."""
    sessions, blocks, sets = [], [], []
    for w in p.new:
        sid = _id(w.key)
        sessions.append({"id": sid, "started_at": w.start, "ended_at": w.end, "closed_at": w.end, "status": "ended",
                         "source": "hevy", "title": w.title})  # fmt: skip
        for position, e in enumerate(w.exercises, start=1):
            key = f"{w.key}|{position}|{e.title}"
            bid = _id(key)
            blocks.append({"id": bid, "session_id": sid, "exercise_slug": e.slug, "position": position,
                           "started_at": w.start, "ended_at": w.end})  # fmt: skip
            sets += _set_rows(bid, key, e, w.start)
    for host, w, exercises in p.added:
        for n, e in enumerate(exercises, start=1):
            key = f"{w.key}|into|{host.id}|{e.title}"
            bid = _id(key)
            blocks.append({"id": bid, "session_id": host.id, "exercise_slug": e.slug,
                           "position": host.last_position + n, "started_at": w.start, "ended_at": w.end})  # fmt: skip
            sets += _set_rows(bid, key, e, w.start)
    return sessions, blocks, sets


async def load_spotter_sessions(db: Database) -> list[SpotterSession]:
    """Every ended session core ran, with the exercises it has sets of (imported sets left out)."""
    async with db.sessions() as s:
        found = (await s.execute(
            select(SessionRow.id, SessionRow.started_at, SessionRow.ended_at)
            .where(SessionRow.source == "spotter", SessionRow.status == "ended")
        )).all()  # fmt: skip
        stats = (await s.execute(
            select(BlockRow.session_id, BlockRow.exercise_slug, func.count(SetRow.id))
            .join(SetRow, SetRow.block_id == BlockRow.id)
            .where(SetRow.weight_source != "import")
            .group_by(BlockRow.session_id, BlockRow.exercise_slug)
        )).all()  # fmt: skip
        last = dict((await s.execute(
            select(BlockRow.session_id, func.max(BlockRow.position)).group_by(BlockRow.session_id)
        )).all())  # fmt: skip
    slugs: dict[uuid.UUID, set[str]] = {}
    counts: Counter = Counter()
    for session_id, slug, n in stats:
        slugs.setdefault(session_id, set()).add(slug)
        counts[session_id] += n
    return [SpotterSession(sid, start, end or start, frozenset(slugs.get(sid, ())), counts[sid], last.get(sid, 0))
            for sid, start, end in found]  # fmt: skip


async def write(db: Database, p: Plan, measurements: list[Measurement]) -> dict[str, int]:
    """Inserts the plan and the measurements in one transaction; rows already there (a second run) are left alone.
    Returns how many rows of each were new."""
    sessions, blocks, sets = rows(p)
    added = {}
    async with db.sessions() as s, s.begin():
        for name, table, values in (("sessions", SessionRow, sessions), ("blocks", BlockRow, blocks),
                                    ("sets", SetRow, sets)):  # fmt: skip
            n = 0
            for chunk in range(0, len(values), 500):
                part = values[chunk : chunk + 500]
                result = await s.execute(pg_insert(table).values(part).on_conflict_do_nothing().returning(table.id))
                n += len(result.all())
            added[name] = n
        n = 0
        for m in measurements:
            stmt = (
                pg_insert(BodyMeasurementRow)
                .values(measured_at=m.at, weight_kg=m.weight_kg, fat_percent=m.fat_percent, source="hevy")
                .on_conflict_do_nothing()
                .returning(BodyMeasurementRow.measured_at)
            )
            n += len((await s.execute(stmt)).all())
        added["measurements"] = n
    return added


def report(p: Plan, measurements: list[Measurement]) -> str:
    """The dry run's summary: what becomes a session, and per overlapping Spotter session what is skipped and added."""
    n_sets = sum(len(e.sets) for w in p.new for e in w.exercises)
    lines = [f"{len(p.new)} Hevy workouts become sessions ({n_sets} sets)"]
    if p.new:
        starts = [w.start for w in p.new]
        lines.append(f"  from {min(starts):%Y-%m-%d} to {max(starts):%Y-%m-%d}")
    days = {}
    for kind, entries in (("adds", p.added), ("skips (Spotter has it)", p.skipped)):
        for host, w, exercises in entries:
            days.setdefault((w.start, host.start), []).append(
                f"{kind}: " + ", ".join(f"{e.title} ({len(e.sets)} sets)" for e in exercises)
            )
    lines.append(f"{len({k[0] for k in days})} Hevy workouts overlap Spotter sessions:")
    for (hevy_start, host_start), what in sorted(days.items()):
        lines.append(f"  {hevy_start:%Y-%m-%d %H:%M} Hevy / Spotter {host_start:%H:%M} UTC: " + "; ".join(what))
    if measurements:
        fat = sum(1 for m in measurements if m.fat_percent is not None)
        lines.append(f"{len(measurements)} body measurements ({fat} with body fat)")
    return "\n".join(lines)
