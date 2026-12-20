"""The main process's view of a session: pose frames from both cameras -> pairing -> fusion -> live counter ->
events. Single-threaded: LiveApp calls handle() and tick() from its loop."""

from __future__ import annotations

import sys
import time
import uuid
from collections import Counter
from collections.abc import Callable
from dataclasses import asdict, replace

from gymvision.exercises import ExerciseConfig
from gymvision.fusion.camera import CameraModel
from gymvision.fusion.fuse import Fuser
from gymvision.live.clips import ClipDone, clip_event
from gymvision.live.counter import LiveConfig, LiveCounter, RepCounted, RepRejected
from gymvision.live.events import camera_event, mode_event, to_event
from gymvision.live.feet import PlantedFeet
from gymvision.live.frames import PoseFrame
from gymvision.live.pairing import Pair, Pairer
from gymvision.live.worker import CameraHealth, Preview

MODES = ("off", "watching", "active")
BOOT_ID = uuid.uuid4().hex  # this process, in /health: core tells a restarted vision (its counters start again)


class Coordinator:
    """front_offset: the active calibration's time_offset_s.front, added to front frame times before pairing. The live
    counter is given the side camera's frame size (from its frames), so a 2D rep whose moving joint was outside the
    image is rejected (LiveConfig.outside_image_fraction).

    A calibration holds only for frames of the size it was made at (another webcam, a changed --side-size): while a
    camera's frames are another size, it is named on stderr and in its message (/health and camera events), and
    counting is 2D."""

    def __init__(
        self,
        exercises: dict[str, ExerciseConfig],
        sink,
        cameras: dict[str, CameraModel] | None = None,
        front_offset: float = 0.0,
        live_config: LiveConfig = LiveConfig(),
        pair_wait: float = 0.16,
        max_dt: float = 0.017,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.exercises, self.sink, self.cameras = exercises, sink, cameras
        self.live_config, self._clock = live_config, clock
        self.pairer = Pairer(max_dt=max_dt, wait=pair_wait, front_offset=front_offset)
        self.fuser = Fuser(cameras)
        self.feet = {"side": PlantedFeet(), "front": PlantedFeet()}
        self.mode = "off"
        self.exercise: ExerciseConfig | None = None
        self.counter: LiveCounter | None = None
        self.previews: dict[str, Preview] = {}
        self.health: dict[str, CameraHealth] = {}
        self.sources = Counter()  # counted frames by where the selected side's value came from
        self.last_rep: dict | None = None
        self.size_problems: dict[str, str] = {}  # camera -> why its calibration does not fit its frames
        self._side_size: tuple[int, int] | None = None  # (width, height) of the side camera's latest frame

    def _now(self, now: float | None) -> float:
        return self._clock() if now is None else now

    def set_mode(self, mode: str, exercise: str | None = None, now: float | None = None) -> None:
        if mode not in MODES:
            raise ValueError(f"unknown mode {mode!r}; expected one of {', '.join(MODES)}")
        if mode == "active" and exercise not in self.exercises:
            raise ValueError(f"unknown exercise {exercise!r}; known: {', '.join(sorted(self.exercises))}")
        now = self._now(now)
        self._end_set(now, "command")
        was_off, self.mode = self.mode == "off", mode
        self.exercise = self.exercises[exercise] if mode == "active" else None
        self.counter = None
        if self.exercise is not None:  # frame_size: reps the side camera did not see are rejected (outside the image)
            self.counter = LiveCounter(self.exercise, self.live_config, frame_size=self._side_size)
        self.fuser.reset()
        for feet in self.feet.values():
            feet.reset()
        if was_off and mode != "off":  # the cameras start: drop the previous run's queues and pairing stats
            self.pairer.reset()
        if mode == "off":  # the cameras are off: no stale picture or "ok" status in /health and the previews
            self.previews.clear()
            self.health.clear()
            self.size_problems.clear()  # checked again (and said again) once the cameras are back
        self.sink.send(mode_event(mode, exercise if mode == "active" else None, now))

    def reset_set(self, now: float | None = None) -> None:
        self._end_set(self._now(now), "command")

    def _end_set(self, now: float, reason: str) -> None:
        if self.counter is not None:
            for e in self.counter.reset(now, reason):
                self._emit(e, now)

    def handle(self, item, now: float | None = None) -> None:
        now = self._now(now)
        if isinstance(item, PoseFrame):
            self._check_size(item)
            if item.camera == "side":
                self._side_size = (item.width, item.height)
                self.pairer.add_side(item, now)
            else:
                self.pairer.add_front(item, now)
        elif isinstance(item, Preview):
            self.previews[item.camera] = item
        elif isinstance(item, CameraHealth):
            previous = self.health.get(item.camera)
            self.health[item.camera] = item
            if previous is None or previous.status != item.status:
                self.sink.send(camera_event(self._with_size_problem(item)))
        elif isinstance(item, ClipDone):
            self.sink.send(clip_event(item, now))

    def tick(self, now: float | None = None) -> None:
        """Count the pairs that are ready, then send any rep the counter held whose wait is over by `now` (the wall
        clock, as frame capture times are): with the side camera stalled no frame would."""
        now = self._now(now)
        for pair in self.pairer.ready(now):
            self._count(pair, now)
        if self.counter is not None:
            for e in self.counter.tick(now):
                self._emit(e, now)

    def _check_size(self, frame: PoseFrame) -> None:
        if self.cameras is None or frame.camera not in self.cameras:
            return
        size, (cw, ch) = (frame.width, frame.height), self.cameras[frame.camera].size
        if size == (cw, ch):
            self.size_problems.pop(frame.camera, None)
        elif frame.camera not in self.size_problems:
            problem = (
                f"frames {frame.width}x{frame.height}, calibrated at {cw}x{ch}: 3D counting is off (recalibrate, or "
                "capture at the calibrated size)"
            )
            self.size_problems[frame.camera] = problem
            print(f"warning: {frame.camera} camera: {problem}", file=sys.stderr)

    def _count(self, pair: Pair, now: float) -> None:
        if self.counter is None:
            return
        ex = self.exercise
        side = pair.side
        size = (side.width, side.height)
        if self.counter.frame_size != size:  # a counter made before the first side frame, or a new resolution
            self.counter.frame_size = size
        side_kps = side.kps
        front_kps = pair.front.kps if pair.front is not None else None
        if ex.planted_feet:
            side_kps = self.feet["side"].hold(side.t, side_kps)
            front_kps = self.feet["front"].hold(side.t, front_kps)
        use_3d = ex.views == "3d" and not self.size_problems
        fused = self.fuser.fuse(side.t, ex.signal, use_3d, side_kps, front_kps, both_sides=ex.sides == "each")
        self.sources["3d" if "3d" in fused.sources.values() else "2d"] += 1
        for e in self.counter.update(side.t, fused.values, side_kps, fused.sources):
            self._emit(e, now)

    def _emit(self, e, now: float) -> None:
        event = to_event(e, self.exercise.slug, now)
        if isinstance(e, RepCounted):
            self.last_rep = event
        elif isinstance(e, RepRejected):  # nothing keeps the event: the log is where a missed rep is looked up
            print(
                f"rep rejected: {self.exercise.slug} set {e.set_index} {e.side} {e.t_start:.2f}-{e.t:.2f} "
                f"({e.t - e.t_start:.2f} s) {e.code}: {e.reason}",
                file=sys.stderr,
                flush=True,
            )
        self.sink.send(event)

    def _with_size_problem(self, health: CameraHealth) -> CameraHealth:
        """The camera's health as /health and camera events tell it: its size problem, if any, in the message."""
        problem = self.size_problems.get(health.camera)
        if not problem:
            return health
        return replace(health, message="; ".join(m for m in (health.message, problem) if m))

    def state(self) -> dict:
        counter = self.counter
        return {
            "mode": self.mode,
            "exercise": self.exercise.slug if self.exercise else None,
            "set": counter.set_index if counter else None,
            "count": counter.count if counter else None,
            "partial_count": counter.partial_count if counter else None,
            "last_rep": self.last_rep,
            "pairing": {
                **self.pairer.stats,
                "pair_rate": self.pairer.pair_rate(),
                "lag_p50_ms": self.pairer.lag_p50_ms(),
                "lag_p95_ms": self.pairer.lag_p95_ms(),
            },
            "sources": dict(self.sources),
            "cameras": {name: asdict(self._with_size_problem(h)) for name, h in self.health.items()},
            "calibrated": self.cameras is not None,
            "events": dict(getattr(self.sink, "stats", {})),
            "boot_id": BOOT_ID,
        }
