"""Vision's events (POST /internal/vision/events): the M2 contract (M2 plan Task 26) plus `recording` (Task 22 here).
Unknown extra fields are ignored, and an unknown event type parses to IgnoredEvent, so vision can add fields and event
types without breaking core."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Any, Literal, get_args

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, field_validator


class _Event(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)
    t: float


class _Sided(_Event):
    side: str | None = None

    @field_validator("side", mode="before")
    @classmethod
    def empty_side_is_none(cls, value: object) -> object:
        """Vision sends the body side it tracked ("left" or "right") for every exercise, per-side or not, and "" only
        when no side was chosen yet: that is no side (NULL in reps.side)."""
        return value or None


class RepEvent(_Sided):
    type: Literal["rep"]
    exercise: str
    set: int
    count: int
    count_by_side: dict[str, int] | None = None
    partial: bool = False
    partial_count: int = 0
    source: str | None = None
    t_start: float
    t_far: float | None = None
    t_end: float
    metrics: dict[str, Any] = Field(default_factory=dict)  # vision's per-rep numbers by form-check name

    @field_validator("metrics", mode="before")
    @classmethod
    def metrics_not_an_object_are_none(cls, value: object) -> object:
        """Any JSON values are taken (core reads only the numbers it knows), so a new kind of metric never turns a
        rep into a 400 vision would drop; null, or anything else that is not an object, is none."""
        return value if isinstance(value, dict) else {}


class RepRejectedEvent(_Sided):
    type: Literal["rep_rejected"]
    exercise: str
    set: int
    code: str | None = None  # stable (vision's REJECT_CODES: too_short, bar_drift, outside_image, posture, ...)
    reason: str  # free text for people; may change
    t_start: float | None = None


class SetIdleEvent(_Event):
    type: Literal["set_idle"]
    exercise: str
    set: int
    reason: str
    count: int = 0
    count_by_side: dict[str, int] | None = None
    partial_count: int = 0


class CameraEvent(_Event):
    type: Literal["camera"]
    camera: str
    status: str
    message: str | None = ""


class ModeEvent(_Event):
    type: Literal["mode"]
    mode: str
    exercise: str | None = None


class RecordingEvent(_Event):
    type: Literal["recording"]
    clip: str
    camera: Literal["side", "front"]  # the recordings table's cameras: another is a 400, not a 500 vision retries
    status: str  # saved | discarded | empty | error
    file: str | None = None  # relative to the recordings root
    t_start: float | None = None
    t_end: float | None = None
    frames: int = 0
    message: str = ""
    part: int = Field(1, ge=1)  # 2, 3, ...: the rest of the clip after vision restarted mid-set (default 1)


@dataclass(frozen=True)
class IgnoredEvent:
    """An event type core does not know (vision added it since): accepted and ignored."""

    type: str


VisionEvent = Annotated[
    RepEvent | RepRejectedEvent | SetIdleEvent | CameraEvent | ModeEvent | RecordingEvent,
    Field(discriminator="type"),
]
_ADAPTER: TypeAdapter = TypeAdapter(VisionEvent)
_TYPES = {get_args(cls.model_fields["type"].annotation)[0] for cls in get_args(get_args(VisionEvent)[0])}  # "rep", ...


def parse_event(data: object):
    """One vision event; ValueError (pydantic's ValidationError is one) when it is not a valid event."""
    if not isinstance(data, dict):
        raise ValueError("expected one JSON object")
    kind = data.get("type")
    if isinstance(kind, str) and kind not in _TYPES:
        return IgnoredEvent(kind)
    return _ADAPTER.validate_python(data)
