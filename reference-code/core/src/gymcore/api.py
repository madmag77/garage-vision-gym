"""REST routes (spec §9; M3 plan Task 17 lists them)."""

from __future__ import annotations

import json
import logging
import uuid
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field, NonNegativeInt

from gymcore import coaching_store, edits, history, progress
from gymcore.auth import require_token
from gymcore.coaching import CoachingIn, target_problems
from gymcore.service import Core, db_failure
from gymcore.vision_events import parse_event
from gymcore.workout import Conflict, HeartRate

log = logging.getLogger(__name__)

router = APIRouter(dependencies=[Depends(require_token)])


def _core(request: Request) -> Core:
    return request.app.state.core


class ExerciseIn(BaseModel):
    slug: str


class WeightIn(BaseModel):
    kg: float = Field(ge=0, le=500)
    source: Literal["dashboard", "voice", "watch"] = "dashboard"


class EndIn(BaseModel):
    reason: Literal["app", "voice", "watch", "dashboard"] = "app"


class HealthWorkoutIn(BaseModel):
    """A workout a health platform saved for a session. `provider` names the platform (a slug: "apple_health",
    "health_connect", ...; core keeps no list), `id` is that platform's id for the workout, stored as given."""

    provider: str = Field(pattern=r"^[a-z][a-z0-9_]{0,31}$")
    # no control characters (Postgres rejects NUL), and at least one non-whitespace character
    id: str = Field(max_length=128, pattern=r"^[^\x00-\x1f\x7f]*[^\s\x00-\x1f\x7f][^\x00-\x1f\x7f]*$")


class HeartRateIn(BaseModel):
    """A heart-rate reading from the Watch (heart-rate spec §2): `bpm` at `t`, the reading's own time (Unix seconds).
    `t` must be finite and before 2100: timeutil.iso can't write an absurd time, and the view shows it."""

    bpm: int = Field(ge=30, le=240)
    t: float = Field(gt=0, lt=4_102_444_800, allow_inf_nan=False)


class HeartRatesIn(BaseModel):
    """A workout's whole heart-rate series (progress spec §2), in any order: one every 5 s is 720 an hour."""

    readings: list[HeartRateIn] = Field(min_length=1, max_length=50_000)


class SidesIn(BaseModel):
    left: NonNegativeInt = Field(le=1000)
    right: NonNegativeInt = Field(le=1000)


class SetValuesIn(BaseModel):
    """A set's numbers: only the given fields change (weight_kg: null clears it). Which ones apply is the exercise's
    measure (edits.columns)."""

    reps: NonNegativeInt | None = Field(None, le=1000)
    reps_by_side: SidesIn | None = None
    distance_m: float | None = Field(None, gt=0, le=10_000)
    duration_s: float | None = Field(None, gt=0, le=10_800)
    weight_kg: float | None = Field(None, ge=0, le=500)

    def given(self) -> dict:
        return self.model_dump(include=self.model_fields_set)


class NewSetIn(SetValuesIn):
    exercise: str

    def given(self) -> dict:
        return self.model_dump(include=self.model_fields_set - {"exercise"})


class RelabelIn(BaseModel):
    exercise: str


# the workout in progress ---------------------------------------------------------------------------------------


@router.post("/sessions")
async def start_session(request: Request, response: Response) -> dict:
    view, created = await _core(request).start_session()
    response.status_code = 201 if created else 200
    return view


@router.get("/sessions/current")
async def current(request: Request) -> dict:
    return _core(request).view()


@router.post("/sessions/current/exercise")
async def select_exercise(body: ExerciseIn, request: Request) -> dict:
    # Which client chose what: the phone's Siri commands send X-Spotter-Via: siri, the dashboard is told by the
    # User-Agent (2026-11-26, Siri chose deadlifts for "Spotter, bench press" and nothing recorded what it had sent).
    via = (request.headers.get("x-spotter-via") or "app")[:20]  # "siri" from the phone's Siri commands
    log.info("exercise chosen: %s via %s (%s)", body.slug, via, (request.headers.get("user-agent") or "?")[:80])
    return await _core(request).select_exercise(body.slug)


@router.post("/sessions/current/weight")
async def set_weight(body: WeightIn, request: Request) -> dict:
    return await _core(request).set_weight(body.kg, body.source)


@router.post("/sessions/current/set/end")
async def end_set(request: Request) -> dict:
    return await _core(request).end_set()


@router.post("/sessions/current/set/start")
async def start_set(request: Request) -> dict:
    """A manual exercise's set (one the cameras don't count): it and its clip start now; End set ends it."""
    return await _core(request).start_set()


@router.post("/sessions/current/heart-rate", status_code=204)
async def heart_rate(body: HeartRateIn, request: Request) -> Response:
    """The Watch's newest reading, at most one every 5 s: kept in memory (the live state's heart_rate, the sets'
    hr_start/hr_avg/hr_max), never stored as it arrives. 409 with no workout in progress."""
    await _core(request).heart_rate(body.bpm, body.t)
    return Response(status_code=204)


@router.post("/sessions/current/end")
async def end_session(request: Request, body: EndIn | None = None) -> dict:
    return await _core(request).end_session((body or EndIn()).reason)


# history --------------------------------------------------------------------------------------------------------------


@router.get("/sessions")
async def sessions(request: Request, limit: int = Query(20, ge=1, le=100), before: datetime | None = None) -> list:
    return await history.list_sessions(_core(request).db, limit=limit, before=before)


@router.get("/sessions/{session_id}")
async def session(session_id: uuid.UUID, request: Request) -> dict:
    out = await history.session_detail(_core(request).db, session_id)
    if out is None:
        raise HTTPException(404, "no such session")
    return out


@router.put("/sessions/{session_id}/health-workout")
async def link_health_workout(session_id: uuid.UUID, body: HealthWorkoutIn, request: Request) -> dict:
    """The health workout a client saved for this session: usually sent after the session ended."""
    try:
        out = await history.link_health_workout(_core(request).db, session_id, body.provider, body.id)
    except Conflict:
        raise
    except Exception as exc:
        raise db_failure(exc, "the health workout was not stored") from exc
    if out is None:
        raise HTTPException(404, "no such session")
    return out


# corrections (manual-exercises spec §3): the edited session's detail comes back ---------------------------------------


@router.patch("/sets/{set_id}")
async def patch_set(set_id: uuid.UUID, body: SetValuesIn, request: Request) -> dict:
    core = _core(request)
    return await core.edit(lambda live: edits.patch_set(core.db, core.catalogue, set_id, body.given(), live))


@router.delete("/sets/{set_id}")
async def delete_set(set_id: uuid.UUID, request: Request) -> dict:
    core = _core(request)
    return await core.edit(lambda live: edits.delete_set(core.db, core.catalogue, set_id, live))


@router.post("/sessions/{session_id}/sets")
async def add_set(session_id: uuid.UUID, body: NewSetIn, request: Request) -> dict:
    core = _core(request)
    return await core.edit(lambda live: edits.add_set(core.db, core.catalogue, session_id, body.exercise,
                                                      body.given(), live, core.clock()))  # fmt: skip


@router.patch("/exercise_blocks/{block_id}")
async def relabel_block(block_id: uuid.UUID, body: RelabelIn, request: Request) -> dict:
    core = _core(request)
    return await core.edit(lambda live: edits.relabel_block(core.db, core.catalogue, block_id, body.exercise, live))


@router.put("/sessions/{session_id}/heart-rate")
async def put_heart_rate(session_id: uuid.UUID, body: HeartRatesIn, request: Request) -> dict:
    """The series the Watch saved, sent after the workout: the sets' numbers again, also for a set whose live readings
    were lost."""
    core = _core(request)
    readings = tuple(sorted((HeartRate(r.t, r.bpm) for r in body.readings), key=lambda r: r.t))
    return await core.edit(lambda live: edits.put_heart_rate(core.db, session_id, readings))


# progress (progress spec §1) -------------------------------------------------------------------------------------


@router.get("/progress/days")
async def progress_days(request: Request) -> list:
    return await progress.days(_core(request).db)


@router.get("/progress/muscles")
async def progress_muscles(request: Request) -> dict:
    core = _core(request)
    return await progress.muscles(core.db, core.catalogue)


@router.get("/progress/exercises")
async def progress_exercises(request: Request) -> list:
    core = _core(request)
    return await progress.exercises(core.db, core.catalogue)


@router.get("/progress/exercises/{slug}")
async def progress_exercise(slug: str, request: Request) -> dict:
    _known(request, slug)
    core = _core(request)
    return await progress.exercise(core.db, core.catalogue[slug])


# exercises -----------------------------------------------------------------------------------------------------


@router.get("/exercises")
async def exercises(request: Request) -> list:
    """The exercises the pickers offer: history-only ones (imported, history_exercises.yaml) are left out."""
    return [ex.summary() for ex in _core(request).catalogue.values() if ex.picker]


# coaching (form-feedback spec §3): cues and targets per exercise, written here, by `gymcore coaching` and by M5 -----


def _known(request: Request, slug: str) -> None:
    if slug not in _core(request).catalogue:
        raise HTTPException(404, f"unknown exercise {slug}")


@router.get("/coaching")
async def coaching_all(request: Request) -> dict:
    """Every exercise's current version: {slug: {cues, targets, source, note, updated_at}}."""
    try:
        return await coaching_store.current_records(_core(request).db)
    except Exception as exc:
        raise db_failure(exc, "coaching") from exc


@router.get("/coaching/{slug}")
async def coaching_current(slug: str, request: Request) -> dict:
    _known(request, slug)
    try:
        record = await coaching_store.current_record(_core(request).db, slug)
    except Exception as exc:
        raise db_failure(exc, "coaching") from exc
    if record is None:
        raise HTTPException(404, f"no coaching for {slug}")
    return record


@router.put("/coaching/{slug}")
async def coaching_put(slug: str, body: CoachingIn, request: Request) -> dict:
    """A new version; the newest is current. The workout reads it when the exercise is next chosen. Each target must
    name one of the exercise's form checks (exercises.yaml), within its range (coaching.target_problems)."""
    _known(request, slug)
    if problem := target_problems(slug, _core(request).catalogue[slug].checks, body.targets):
        raise HTTPException(422, problem)
    try:
        return await coaching_store.put_coaching(_core(request).db, slug, body)
    except Exception as exc:
        raise db_failure(exc, "coaching") from exc


@router.get("/coaching/{slug}/history")
async def coaching_versions(slug: str, request: Request) -> list:
    """Every version, newest first."""
    _known(request, slug)
    try:
        return await coaching_store.coaching_history(_core(request).db, slug)
    except Exception as exc:
        raise db_failure(exc, "coaching") from exc


# vision and diagnostics ----------------------------------------------------------------------------------------


@router.post("/internal/vision/events", status_code=204)
async def vision_events(request: Request) -> Response:
    try:
        event = parse_event(json.loads(await request.body()))
    except ValueError as exc:
        raise HTTPException(400, f"not a vision event: {str(exc)[:300]}") from exc
    await _core(request).vision_event(event)
    return Response(status_code=204)


@router.get("/internal/latency")
async def latency(request: Request) -> dict:
    return _core(request).latency.summary()
