"""Times: the workout works in Unix seconds (vision's clock, the box's clock); Postgres stores timestamptz; the API
speaks ISO 8601 UTC with milliseconds."""

from __future__ import annotations

from datetime import UTC, datetime


def to_dt(t: float) -> datetime:
    return datetime.fromtimestamp(t, UTC)


def to_t(dt: datetime) -> float:
    return dt.timestamp()


def iso(t: float | None) -> str | None:
    if t is None:
        return None
    return to_dt(t).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def iso_dt(dt: datetime | None) -> str | None:
    return None if dt is None else iso(to_t(dt))
