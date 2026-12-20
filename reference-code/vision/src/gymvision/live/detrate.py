"""Adaptive person-detector rate: detect every 5 frames normally, back off to 10 when frames run late."""

from __future__ import annotations

import numpy as np


class DetRateController:
    """How often RtmlibEstimator runs the YOLOX detector (`det_every`), from how late frames are.

    update() takes each frame's age when pose finished (capture -> done, ms) and the frames latest-frame-wins dropped
    before it. Every `window` frames it judges the window:
    - late: p95 age above `up_ms`, or more than `max_drops` frames dropped (a single drop is noise, not load);
    - calm: p95 below `down_ms` (and not late);
    - in between: neither.
    It backs off only on SUSTAINED lateness, `late_windows` late windows in a row: detect less often,
    n + max(1, n // 2) up to n_max (5 -> 7 -> 10). After `calm_windows` calm windows in a row: n - 1, down to n_min.
    Any other window breaks both streaks. The gap between down_ms and up_ms and the streaks are the hysteresis.
    A frame without an age (NaN) is no data: it is not part of a window (its drops still count).

    Measured (docs/benchmarks/2026-11-m1-python-throughput.md): idle GPU, N = 5: p95 49 ms; alongside training N = 5:
    p95 108-115 ms, N = 10: 93 ms. Detector frames are the slow ones, so detecting less often lowers the tail.
    """

    def __init__(
        self,
        n_min: int = 5,
        n_max: int = 10,
        window: int = 30,
        up_ms: float = 90.0,
        down_ms: float = 60.0,
        calm_windows: int = 3,
        late_windows: int = 2,
        max_drops: int = 3,
    ) -> None:
        if n_min < 1 or n_max < n_min:
            raise ValueError(f"need 1 <= n_min <= n_max, got {n_min}, {n_max}")
        if not down_ms < up_ms:
            raise ValueError(f"down_ms ({down_ms}) must be below up_ms ({up_ms})")
        if window < 1 or calm_windows < 1 or late_windows < 1:
            raise ValueError("window, calm_windows and late_windows must be >= 1")
        if max_drops < 0:
            raise ValueError(f"max_drops must be >= 0, got {max_drops}")
        self.n_min, self.n_max = n_min, n_max
        self.window, self.up_ms, self.down_ms, self.calm_windows = window, up_ms, down_ms, calm_windows
        self.late_windows, self.max_drops = late_windows, max_drops
        self.n = n_min
        self.changes = 0
        self._ages: list[float] = []
        self._drops = 0
        self._calm = 0
        self._late = 0

    def update(self, age_ms: float, dropped: int = 0) -> int:
        """Record one processed frame; returns det_every for the next frame."""
        self._drops += dropped
        if not np.isfinite(age_ms):
            return self.n
        self._ages.append(age_ms)
        if len(self._ages) < self.window:
            return self.n
        p95 = float(np.percentile(self._ages, 95))
        drops = self._drops
        self._ages.clear()
        self._drops = 0
        new = self.n
        if p95 > self.up_ms or drops > self.max_drops:
            self._calm = 0
            self._late += 1
            if self._late >= self.late_windows:
                self._late = 0
                new = min(self.n_max, self.n + max(1, self.n // 2))
        elif p95 < self.down_ms:
            self._late = 0
            self._calm += 1
            if self._calm >= self.calm_windows:
                self._calm = 0
                new = max(self.n_min, self.n - 1)
        else:
            self._calm = 0
            self._late = 0
        if new != self.n:
            self.changes += 1
            self.n = new
        return self.n
