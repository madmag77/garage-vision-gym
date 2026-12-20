"""Mapping the camera's CLOCK_MONOTONIC timestamps to CLOCK_REALTIME, which chrony keeps in step with the box."""

from __future__ import annotations

import time
from collections.abc import Callable


def realtime_minus_monotonic_ns(samples: int = 5) -> int:
    """CLOCK_REALTIME - CLOCK_MONOTONIC now, from the tightest of a few back-to-back reads."""
    best = None
    for _ in range(samples):
        m0 = time.monotonic_ns()
        r = time.time_ns()
        m1 = time.monotonic_ns()
        if best is None or m1 - m0 < best[0]:
            best = (m1 - m0, r - (m0 + m1) // 2)
    return best[1]


class MonoToRealtime:
    """mono_ns -> realtime ns. The offset is re-measured every refresh_s, so chrony's slewing is followed."""

    def __init__(
        self,
        refresh_s: float = 1.0,
        monotonic_ns: Callable[[], int] = time.monotonic_ns,
        measure: Callable[[], int] = realtime_minus_monotonic_ns,
    ) -> None:
        self.refresh_ns = int(refresh_s * 1e9)
        self._mono, self._measure = monotonic_ns, measure
        self._offset: int | None = None
        self._at = 0

    def __call__(self, mono_ns: int) -> int:
        now = self._mono()
        if self._offset is None or now - self._at >= self.refresh_ns:
            self._offset, self._at = self._measure(), now
        return mono_ns + self._offset
