"""Settings from the environment (deploy/.env on the box). Secrets never have defaults."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, field, fields
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
DEFAULT_EXERCISES = REPO / "vision" / "src" / "gymvision" / "exercises.yaml"
DEFAULT_DASHBOARD = REPO / "dashboard" / "dist"
MIN_TOKEN_LENGTH = 32


@dataclass(frozen=True)
class Timing:
    """Workout timing (spec §4, §5). set_gap_s and switch_gap_s mirror vision's LiveConfig (set_gap_seconds,
    switch_gap_seconds): vision ends a set after them, and core's backstop closes it grace_s later if vision did
    not. grace_s is long because vision never cuts a rep in progress: its no-rep reset also waits until every lane
    has been in one phase for set_gap_s, so a slow rep begun just before the gap can hold vision's set open until
    about 2 x set_gap_s after the last rep; 12 s covers that plus 4 s for the event to arrive (M3 plan Decision 2).
    An exercise's own set_gap_seconds in exercises.yaml (deadlift: 15 s) replaces set_gap_s for it, in both. grace_s
    stays 12 s: the "2 x set_gap_s" bound is set_gap_s plus the longest rep, and the deadlift's max_rep_seconds (8 s)
    keeps that within 15 + 8 + 4 s for the event. An exercise given a longer set_gap_seconds should also set
    max_rep_seconds <= 8 s, or the backstop can close a set while a slow rep is in progress.
    Overridable as GYM_SET_GAP_S, GYM_SWITCH_GAP_S, GYM_GRACE_S, GYM_IDLE_TIMEOUT_S, GYM_PRE_ROLL_S,
    GYM_POST_ROLL_S, GYM_MANUAL_SET_MAX_S."""

    set_gap_s: float = 8.0
    switch_gap_s: float = 30.0
    grace_s: float = 12.0
    idle_timeout_s: float = 1200.0
    pre_roll_s: float = 5.0
    post_roll_s: float = 2.0
    manual_set_max_s: float = 600.0  # a manual set (no rep counting) still open this long is closed: End was forgotten


@dataclass(frozen=True)
class Settings:
    database_url: str
    api_token: str
    vision_url: str = "http://127.0.0.1:8091"
    host: str = "0.0.0.0"
    port: int = 8090
    exercises_file: Path = DEFAULT_EXERCISES
    dashboard_dir: Path | None = None
    recordings_dir: Path | None = None  # set clips (vision's --clips): a deleted set's folder goes; None keeps them
    timing: Timing = field(default_factory=Timing)

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> Settings:
        env = os.environ if env is None else env
        missing = [k for k in ("GYM_DATABASE_URL", "GYM_API_TOKEN") if not env.get(k)]
        if missing:
            raise ValueError(f"missing settings: {', '.join(missing)} (see deploy/.env.example)")
        token = env["GYM_API_TOKEN"]
        if len(token) < MIN_TOKEN_LENGTH:
            raise ValueError(
                f"GYM_API_TOKEN must be at least {MIN_TOKEN_LENGTH} characters (`gymcore token` makes one)"
            )
        base = Timing()
        timing = Timing(
            **{f.name: float(env.get(f"GYM_{f.name.upper()}", getattr(base, f.name))) for f in fields(Timing)}
        )
        dashboard = env.get("GYM_DASHBOARD_DIR")
        recordings = env.get("GYM_RECORDINGS_DIR")
        return cls(
            database_url=env["GYM_DATABASE_URL"],
            api_token=token,
            vision_url=env.get("GYM_VISION_URL", "http://127.0.0.1:8091"),
            host=env.get("GYM_HOST", "0.0.0.0"),
            port=int(env.get("GYM_PORT", "8090")),
            exercises_file=Path(env.get("GYM_EXERCISES_FILE", str(DEFAULT_EXERCISES))),
            dashboard_dir=Path(dashboard) if dashboard else (DEFAULT_DASHBOARD if DEFAULT_DASHBOARD.is_dir() else None),
            timing=timing,
            recordings_dir=Path(recordings) if recordings else None,
        )
