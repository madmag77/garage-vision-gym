"""Postgres tables (spec §6, with the M3 plan's additions, and `coaching` from the form-feedback spec; `calibrations`
comes with M5's import, `devices` with M4, `reports` and `media_assets` with M5; `exercises.measure` and
`sets.distance_m`/`duration_s` with the manual-exercises plan, 0005; `sets.hr_start`/`hr_avg`/`hr_max` with the
heart-rate plan, 0006; `sessions.source`/`title`, the 'import' weight source and `body_measurements` with the
Hevy import, 0007). Keep in step with migrations/versions/: test_migrations fails if they differ."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Integer,
    SmallInteger,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import DOUBLE_PRECISION, JSONB, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

TZ = DateTime(timezone=True)
ID = UUID(as_uuid=True)


def jsonb() -> JSONB:
    return JSONB(none_as_null=True)  # Python None is SQL NULL, not JSON 'null'


class Base(DeclarativeBase):
    pass


class ExerciseRow(Base):
    __tablename__ = "exercises"
    slug: Mapped[str] = mapped_column(Text, primary_key=True)
    name: Mapped[str] = mapped_column(Text)
    category: Mapped[str] = mapped_column(Text)
    views: Mapped[str | None] = mapped_column(Text)  # NULL: a manual exercise (vision does not count it)
    sides: Mapped[str] = mapped_column(Text)
    counter_config: Mapped[dict] = mapped_column(jsonb())
    measure: Mapped[str] = mapped_column(Text, server_default=text("'reps'"))  # reps | distance (m) | time (s)
    __table_args__ = (
        CheckConstraint("views IN ('3d', 'side_only')", name="exercises_views"),
        CheckConstraint("sides IN ('either', 'each', 'both')", name="exercises_sides"),
        CheckConstraint("measure IN ('reps', 'distance', 'time')", name="exercises_measure"),
    )


class SessionRow(Base):
    __tablename__ = "sessions"
    id: Mapped[uuid.UUID] = mapped_column(ID, primary_key=True)
    started_at: Mapped[datetime] = mapped_column(TZ)
    ended_at: Mapped[datetime | None] = mapped_column(TZ)  # the workout's end (a timeout: its last activity)
    # when core ended it (a timeout: 20 minutes or more after ended_at; hours after it if core or Postgres was down)
    closed_at: Mapped[datetime | None] = mapped_column(TZ)
    status: Mapped[str] = mapped_column(Text)
    ended_reason: Mapped[str | None] = mapped_column(Text)
    health_provider: Mapped[str | None] = mapped_column(Text)  # "apple_health", "health_connect", ...
    health_workout_id: Mapped[str | None] = mapped_column(Text)  # the platform's id of the workout, as it sent it
    source: Mapped[str] = mapped_column(Text, server_default=text("'spotter'"))  # spotter | hevy (an imported workout)
    title: Mapped[str | None] = mapped_column(Text)  # an imported workout's title in its app ("Home based")
    __table_args__ = (
        CheckConstraint("status IN ('open', 'ended')", name="sessions_status"),
        CheckConstraint("ended_reason IN ('voice', 'watch', 'app', 'dashboard', 'timeout')", name="sessions_reason"),
        CheckConstraint("(health_provider IS NULL) = (health_workout_id IS NULL)", name="sessions_health_workout"),
        CheckConstraint("source IN ('spotter', 'hevy')", name="sessions_source"),
        Index("sessions_one_open", "status", unique=True, postgresql_where=text("status = 'open'")),
        Index("sessions_started_at", "started_at"),
    )


class BlockRow(Base):
    __tablename__ = "exercise_blocks"
    id: Mapped[uuid.UUID] = mapped_column(ID, primary_key=True)
    session_id: Mapped[uuid.UUID] = mapped_column(ID, ForeignKey("sessions.id", ondelete="CASCADE"))
    exercise_slug: Mapped[str] = mapped_column(Text, ForeignKey("exercises.slug"))
    position: Mapped[int] = mapped_column(Integer)
    started_at: Mapped[datetime] = mapped_column(TZ)
    ended_at: Mapped[datetime | None] = mapped_column(TZ)
    __table_args__ = (
        UniqueConstraint("session_id", "position", name="exercise_blocks_position"),
        Index("exercise_blocks_exercise", "exercise_slug"),  # an exercise's last session (store.load_last_session)
    )


class SetRow(Base):
    __tablename__ = "sets"
    id: Mapped[uuid.UUID] = mapped_column(ID, primary_key=True)
    block_id: Mapped[uuid.UUID] = mapped_column(ID, ForeignKey("exercise_blocks.id", ondelete="CASCADE"))
    position: Mapped[int] = mapped_column(Integer)
    weight_kg: Mapped[float | None] = mapped_column(DOUBLE_PRECISION)
    weight_source: Mapped[str] = mapped_column(Text)
    reps: Mapped[int] = mapped_column(Integer)
    partial_reps: Mapped[int] = mapped_column(Integer)
    reps_by_side: Mapped[dict | None] = mapped_column(jsonb())
    reps_edited: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    distance_m: Mapped[float | None] = mapped_column(DOUBLE_PRECISION)  # an exercise measured in metres
    duration_s: Mapped[float | None] = mapped_column(DOUBLE_PRECISION)  # an exercise measured in seconds
    # the Watch's heart rate when the set began, its average and maximum (workout.set_heart_rate; NULL: no readings)
    hr_start: Mapped[int | None] = mapped_column(SmallInteger)
    hr_avg: Mapped[int | None] = mapped_column(SmallInteger)
    hr_max: Mapped[int | None] = mapped_column(SmallInteger)
    started_at: Mapped[datetime] = mapped_column(TZ)
    ended_at: Mapped[datetime | None] = mapped_column(TZ)
    # vision's set number and running counts at the set's last rep (workout.SetRec): restored after a core restart
    vision_set: Mapped[int | None] = mapped_column(Integer)
    vision_count: Mapped[int | None] = mapped_column(Integer)
    vision_partial_count: Mapped[int | None] = mapped_column(Integer)
    __table_args__ = (
        UniqueConstraint("block_id", "position", name="sets_position"),
        CheckConstraint(
            "weight_source IN ('auto', 'voice', 'watch', 'dashboard', 'edit', 'import')", name="sets_weight_source"
        ),  # fmt: skip
    )


class RepRow(Base):
    __tablename__ = "reps"
    id: Mapped[uuid.UUID] = mapped_column(ID, primary_key=True)
    set_id: Mapped[uuid.UUID] = mapped_column(ID, ForeignKey("sets.id", ondelete="CASCADE"))
    position: Mapped[int] = mapped_column(Integer)
    t_start: Mapped[datetime] = mapped_column(TZ)
    t_far: Mapped[datetime | None] = mapped_column(TZ)
    t_end: Mapped[datetime] = mapped_column(TZ)
    side: Mapped[str | None] = mapped_column(Text)
    flags: Mapped[dict] = mapped_column(jsonb(), server_default=text("'{}'::jsonb"))
    metrics: Mapped[dict] = mapped_column(jsonb(), server_default=text("'{}'::jsonb"))
    __table_args__ = (UniqueConstraint("set_id", "position", name="reps_position"),)


class RecordingRow(Base):
    __tablename__ = "recordings"
    id: Mapped[uuid.UUID] = mapped_column(ID, primary_key=True)
    set_id: Mapped[uuid.UUID] = mapped_column(ID, ForeignKey("sets.id", ondelete="CASCADE"))
    camera: Mapped[str] = mapped_column(Text)
    part: Mapped[int] = mapped_column(Integer, server_default=text("1"))  # 2, 3, ...: after a vision restart mid-set
    path: Mapped[str] = mapped_column(Text)  # relative to the recordings root (/data/gym-app/recordings)
    t_start: Mapped[datetime] = mapped_column(TZ)
    t_end: Mapped[datetime] = mapped_column(TZ)
    deleted_at: Mapped[datetime | None] = mapped_column(TZ)
    __table_args__ = (
        UniqueConstraint("set_id", "camera", "part", name="recordings_set_camera_part"),
        CheckConstraint("camera IN ('side', 'front')", name="recordings_camera"),
        CheckConstraint("part >= 1", name="recordings_part"),
    )


class JobRow(Base):
    __tablename__ = "jobs"
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    kind: Mapped[str] = mapped_column(Text)
    session_id: Mapped[uuid.UUID | None] = mapped_column(ID, ForeignKey("sessions.id", ondelete="SET NULL"))
    status: Mapped[str] = mapped_column(Text)
    attempts: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    run_after: Mapped[datetime] = mapped_column(TZ, server_default=text("now()"))
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(TZ, server_default=text("now()"))
    updated_at: Mapped[datetime] = mapped_column(TZ, server_default=text("now()"))
    __table_args__ = (
        CheckConstraint("status IN ('queued', 'running', 'done', 'failed')", name="jobs_status"),
        Index("jobs_queue", "status", "run_after"),
    )


class CoachingRow(Base):
    """An exercise's cues and form targets (form-feedback spec §3). Append-only: the newest row per exercise is the
    current record, the older ones its history."""

    __tablename__ = "coaching"
    id: Mapped[uuid.UUID] = mapped_column(ID, primary_key=True)
    seq: Mapped[int] = mapped_column(BigInteger, Identity())  # breaks ties between versions made in the same instant
    exercise_slug: Mapped[str] = mapped_column(Text, ForeignKey("exercises.slug"))
    cues: Mapped[list] = mapped_column(jsonb())  # 0-4 strings of 1-60 characters (coaching.CoachingIn)
    targets: Mapped[dict] = mapped_column(jsonb())  # form-check name -> the number in place of its YAML aim
    source: Mapped[str] = mapped_column(Text)
    note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(TZ, server_default=text("now()"))
    __table_args__ = (
        CheckConstraint("source IN ('manual', 'analysis')", name="coaching_source"),
        # the newest row of an exercise: Postgres scans the index backwards for created_at DESC, seq DESC
        Index("coaching_current", "exercise_slug", "created_at", "seq"),
    )


class BodyMeasurementRow(Base):
    """A body measurement by date (imported from Hevy: weight, and body fat where it was taken)."""

    __tablename__ = "body_measurements"
    measured_at: Mapped[datetime] = mapped_column(TZ, primary_key=True)
    weight_kg: Mapped[float | None] = mapped_column(DOUBLE_PRECISION)
    fat_percent: Mapped[float | None] = mapped_column(DOUBLE_PRECISION)
    source: Mapped[str] = mapped_column(Text)  # hevy
