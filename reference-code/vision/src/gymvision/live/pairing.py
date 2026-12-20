"""Pairing each side-camera frame with the front-camera frame nearest in time."""

from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass

import numpy as np

from gymvision.live.frames import PoseFrame


@dataclass(frozen=True)
class Pair:
    side: PoseFrame
    front: PoseFrame | None
    dt: float | None  # corrected front time - side time, seconds


class Pairer:
    """The side camera drives: every side frame comes out of ready() once, in order, with the front frame nearest in
    time (front times plus front_offset, the calibration's time_offset_s.front) if one is within max_dt, else None.
    A side frame is held until a front frame at or after its time has arrived (no closer one can come), `wait`
    seconds after it arrived, or at once while the front stream is stale (nothing for front_stale seconds). The wait
    is 160 ms because front frames (H.264 over the LAN) reach the box about 85 ms after capture, so the partner
    captured just after a side frame arrives about that long after it.

    stats: unpaired is the total of stale (released because the front stream was stale, also before any front frame),
    timeout (released by the wait, no front frame at or after its time arrived) and no_match (a front frame at or
    after its time arrived, but none within max_dt). The lag of a pair is the paired front frame's arrival minus the
    side frame's arrival; lag_p50_ms / lag_p95_ms are over the last 300 pairs.
    Lag is measured on pairs only, so it cannot exceed `wait`; a rising `timeout` count is what shows the wait is
    too short."""

    def __init__(
        self, max_dt: float = 0.017, wait: float = 0.16, front_offset: float = 0.0, front_stale: float = 0.5
    ) -> None:
        self.max_dt, self.wait, self.front_offset, self.front_stale = max_dt, wait, front_offset, front_stale
        self.reset()

    def reset(self) -> None:
        """Forget queues and stats (the cameras have just started)."""
        self._side: deque[tuple[float, PoseFrame]] = deque()  # (arrival, frame)
        self._front: deque[tuple[float, PoseFrame]] = deque()  # (arrival, frame)
        self._front_arrival = -math.inf
        self._lags: deque[float] = deque(maxlen=300)  # seconds, front arrival - side arrival, per pair
        self.stats = {
            "side": 0, "front": 0, "paired": 0, "unpaired": 0, "stale": 0, "timeout": 0, "no_match": 0,
            "abs_dt_sum": 0.0,
        }  # fmt: skip

    def _ft(self, frame: PoseFrame) -> float:
        return frame.t + self.front_offset

    def add_side(self, frame: PoseFrame, now: float) -> None:
        self.stats["side"] += 1
        self._side.append((now, frame))

    def add_front(self, frame: PoseFrame, now: float) -> None:
        self.stats["front"] += 1
        self._front.append((now, frame))
        self._front_arrival = now
        while len(self._front) > 90:  # 3 s: nothing older can still be a partner
            self._front.popleft()

    def ready(self, now: float) -> list[Pair]:
        out = []
        stale = now - self._front_arrival > self.front_stale
        while self._side:
            arrived, side = self._side[0]
            newest = self._ft(self._front[-1][1]) if self._front else -math.inf
            if not (stale or newest >= side.t or now - arrived >= self.wait):
                break
            self._side.popleft()
            best = min(self._front, key=lambda af: abs(self._ft(af[1]) - side.t), default=None)
            if best is not None and abs(self._ft(best[1]) - side.t) <= self.max_dt:
                dt = self._ft(best[1]) - side.t
                self._lags.append(best[0] - arrived)
                self.stats["paired"] += 1
                self.stats["abs_dt_sum"] += abs(dt)
                out.append(Pair(side, best[1], dt))
            else:
                self.stats["unpaired"] += 1
                self.stats["stale" if stale else "no_match" if newest >= side.t else "timeout"] += 1
                out.append(Pair(side, None, None))
            while self._front and self._ft(self._front[0][1]) < side.t - self.max_dt:
                self._front.popleft()  # too old for this side frame, so for every later one too
        return out

    def pair_rate(self) -> float:
        done = self.stats["paired"] + self.stats["unpaired"]
        return self.stats["paired"] / done if done else 0.0

    def mean_abs_dt_ms(self) -> float | None:
        return self.stats["abs_dt_sum"] / self.stats["paired"] * 1000 if self.stats["paired"] else None

    def _lag_ms(self, q: float) -> float | None:
        return float(np.percentile(self._lags, q)) * 1000 if self._lags else None

    def lag_p50_ms(self) -> float | None:
        return self._lag_ms(50)

    def lag_p95_ms(self) -> float | None:
        return self._lag_ms(95)
