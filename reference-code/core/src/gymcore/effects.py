"""What the workout state machine asks the outside world to do. Database effects are saved by store.apply in one
transaction; VisionMode/VisionCommand go to vision in order (vision_link.py); Notice is shown on the dashboard."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field


@dataclass(frozen=True)
class SessionOpened:
    session_id: uuid.UUID
    t: float


@dataclass(frozen=True)
class SessionClosed:
    session_id: uuid.UUID
    t: float  # the workout's end (a timeout: the last activity)
    reason: str  # voice | watch | app | dashboard | timeout
    closed_t: float  # when it was ended: "end" again within RECENT_END_S of this answers with this session


@dataclass(frozen=True)
class BlockOpened:
    block_id: uuid.UUID
    session_id: uuid.UUID
    slug: str
    position: int
    t: float


@dataclass(frozen=True)
class BlockClosed:
    block_id: uuid.UUID
    t: float


@dataclass(frozen=True)
class SetOpened:
    set_id: uuid.UUID
    block_id: uuid.UUID
    position: int
    weight_kg: float | None
    weight_source: str
    t: float


@dataclass(frozen=True)
class SetWeight:
    set_id: uuid.UUID
    weight_kg: float
    weight_source: str


@dataclass(frozen=True)
class RepAdded:
    rep_id: uuid.UUID
    set_id: uuid.UUID
    position: int
    t_start: float
    t_far: float | None
    t_end: float
    partial: bool
    side: str | None
    source: str | None
    set_reps: int  # the set's totals after this rep
    set_partial: int
    set_by_side: dict | None
    vision_set: int | None = None  # vision's set number and (count, partial_count) at this rep, kept with the set so
    vision_counts: tuple[int, int] | None = None  # a restarted core still tells vision's resends and new sets apart
    # coaching.judge_rep's: each check's value by name, and form (the missed checks)
    metrics: dict = field(default_factory=dict)


@dataclass(frozen=True)
class SetVisionReset:
    """Vision restarted (its mode event) with the set open: the set forgets vision's set number and counts, so a
    reload or a restarted core takes the new counter's reps rather than dropping them as resends of the old ones."""

    set_id: uuid.UUID


@dataclass(frozen=True)
class SetClosed:
    set_id: uuid.UUID
    t: float
    reps: int
    partial_reps: int
    reps_by_side: dict | None
    distance_m: float | None = None  # a manual set's number, when its exercise measures metres
    duration_s: float | None = None  # ... or seconds
    hr_start: int | None = None  # the heart rate when the set began, its average and maximum (workout.set_heart_rate)
    hr_avg: int | None = None
    hr_max: int | None = None


@dataclass(frozen=True)
class SetDiscarded:
    set_id: uuid.UUID


@dataclass(frozen=True)
class RecordingSaved:
    set_id: uuid.UUID
    camera: str
    path: str
    t_start: float
    t_end: float
    part: int = 1  # 2, 3, ...: the rest of the set's clip after a vision restart


@dataclass(frozen=True)
class JobQueued:
    kind: str
    session_id: uuid.UUID


@dataclass(frozen=True)
class VisionMode:
    mode: str  # off | watching | active
    exercise: str | None


@dataclass(frozen=True)
class VisionCommand:
    command: dict  # {"command": "reset_set" | "record_start" | "record_stop", ...}


@dataclass(frozen=True)
class Notice:
    text: str


DB_EFFECTS = (
    SessionOpened, SessionClosed, BlockOpened, BlockClosed, SetOpened, SetWeight, RepAdded, SetVisionReset, SetClosed,
    SetDiscarded, RecordingSaved, JobQueued,
)  # fmt: skip
