"""Test helpers: the real catalogue, deterministic ids, vision event builders. Batch 4 adds a fake vision client and
a settable clock."""

from __future__ import annotations

import itertools
import uuid

from gymcore.config import DEFAULT_EXERCISES
from gymcore.exercises import load_catalogue
from gymcore.vision_events import parse_event

CATALOGUE = load_catalogue(DEFAULT_EXERCISES)
T0 = 1_800_000_000.0  # 2027-01-15 08:00:00 UTC

# the spec's first record (form-feedback spec §3): the dumbbell row's cues and targets after the 2026-11-23 review
COACHING_SEED = {
    "cues": ["Shoulders level: no twist at the top", "Eyes 1 m ahead, flat back", "1 s up, squeeze, 2 s down",
             "Elbow to your back pocket"],
    "targets": {"lowering": 1.5, "twist": 6},
    "source": "manual",
    "note": "form review of the 2026-11-23 workout, set 3",
}  # fmt: skip


def ids():
    """A new_id for Workout: UUID(int=1), UUID(int=2), ..."""
    counter = itertools.count(1)
    return lambda: uuid.UUID(int=next(counter))


def rep(t_end: float, *, set: int = 1, count: int = 1, exercise: str = "squat", partial: bool = False,
        partial_count: int | None = None, side: str | None = "right", by_side: dict | None = None,
        duration: float = 2.0, t_far: float | None = None, metrics: dict | None = None) -> dict:  # fmt: skip
    """A vision rep event. count and partial_count are vision's running totals for its set (a full rep raises
    count, a partial one partial_count); partial_count defaults to 1 for a partial rep, else 0. t_far defaults to
    halfway; metrics (vision's, by form-check name, e.g. {"lowering": 0.8, "twist": 11.5}) are sent only when
    given, as an older vision does."""
    partial_count = int(partial) if partial_count is None else partial_count
    return {
        "type": "rep", "t": t_end, "exercise": exercise, "set": set, "count": count, "count_by_side": by_side,
        "partial": partial, "partial_count": partial_count, "side": side, "source": "3d", "t_start": t_end - duration,
        "t_far": t_end - duration / 2 if t_far is None else t_far, "t_end": t_end, "extreme": 80.0,
        "emitted_at": t_end + 0.05, "latency_ms": 50.0, **({"metrics": metrics} if metrics is not None else {}),
    }  # fmt: skip


def set_idle(t: float, *, set: int = 1, exercise: str = "squat", count: int = 0, reason: str = "no_rep") -> dict:
    return {
        "type": "set_idle", "t": t, "exercise": exercise, "set": set, "reason": reason, "count": count,
        "count_by_side": None, "partial_count": 0,
    }  # fmt: skip


def rejected(t: float, *, exercise: str = "squat", reason: str = "bar drifted", code: str | None = None) -> dict:
    return {"type": "rep_rejected", "t": t, "exercise": exercise, "set": 1, "t_start": t - 2, "reason": reason,
            "side": "left", **({"code": code} if code else {})}  # fmt: skip


def recording(clip: str, camera: str, *, status: str = "saved", t_start: float = T0, t_end: float = T0 + 20,
              part: int = 1) -> dict:  # fmt: skip
    stem = camera if part == 1 else f"{camera}-p{part}"
    return {
        "type": "recording", "t": t_end + 45, "clip": clip, "camera": camera, "status": status,
        "file": f"{clip}/{stem}.h264" if status == "saved" else None, "t_start": t_start, "t_end": t_end,
        "frames": 600 if status == "saved" else 0, "message": "", "part": part,
    }  # fmt: skip


def ev(data: dict):
    return parse_event(data)


from gymcore.vision import VisionRejected, VisionUnavailable  # noqa: E402

TOKEN = "test-token-" + "x" * 32


class FakeVision:
    """Stands in for HttpVision: records control commands, answers health and previews like vision-live."""

    def __init__(self) -> None:
        self.commands: list[dict] = []
        self.mode, self.exercise = "off", None
        self.cameras = {"side": {"status": "ok", "message": ""}, "front": {"status": "ok", "message": ""}}
        self.jpegs: dict[str, bytes] = {}
        self.events: dict = {}  # /health's "events": the HttpSink's stats, e.g. {"auth_failing": True}
        self.boot_id = "vision-1"  # /health's process id: a new one when vision restarts
        self.down = False
        self.reject: set[str] = set()  # command or mode names answered with 400

    async def control(self, command: dict) -> None:
        if self.down:
            raise VisionUnavailable("connection refused")
        name = command.get("command") or command.get("mode")
        if name in self.reject:
            raise VisionRejected(f"400 {name}")
        self.commands.append(dict(command))
        if "mode" in command:
            self.mode, self.exercise = command["mode"], command.get("exercise")

    async def health(self) -> dict:
        if self.down:
            raise VisionUnavailable("connection refused")
        return {"mode": self.mode, "exercise": self.exercise, "cameras": self.cameras, "events": self.events,
                "boot_id": self.boot_id}  # fmt: skip

    async def preview(self, camera: str) -> bytes | None:
        if self.down:
            raise VisionUnavailable("connection refused")
        return self.jpegs.get(camera)

    async def aclose(self) -> None:
        pass

    def modes(self) -> list[tuple[str, str | None]]:
        return [(c["mode"], c.get("exercise")) for c in self.commands if "mode" in c]

    def of(self, name: str) -> list[dict]:
        return [c for c in self.commands if c.get("command") == name]


class Clock:
    """A settable time.time()."""

    def __init__(self, t: float = T0) -> None:
        self.t = t

    def __call__(self) -> float:
        return self.t
