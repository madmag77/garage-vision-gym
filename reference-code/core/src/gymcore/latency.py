"""Capture -> dashboard latency samples (spec §7: < 150 ms). The dashboard acks each rep it renders with the rep's
capture time `t`; the sample is core's clock at the ack minus `t`, so it includes the ack's trip back."""

from __future__ import annotations

import math
from collections import deque


class LatencyStats:
    def __init__(self, keep: int = 500) -> None:
        self._samples: deque[float] = deque(maxlen=keep)

    def add(self, ms: float) -> None:
        if 0 <= ms < 60_000:  # anything else is a clock problem, not a latency
            self._samples.append(float(ms))

    def summary(self) -> dict:
        data = sorted(self._samples)
        if not data:
            return {"n": 0, "p50_ms": None, "p95_ms": None, "max_ms": None}

        def rank(p: float) -> float:
            return round(data[max(0, math.ceil(p * len(data)) - 1)], 1)

        return {"n": len(data), "p50_ms": rank(0.5), "p95_ms": rank(0.95), "max_ms": round(data[-1], 1)}
