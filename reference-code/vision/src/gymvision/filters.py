"""One-Euro filter (Casiez et al. 2012): low lag when moving, strong smoothing when still."""

from __future__ import annotations

import math

import numpy as np


class OneEuroFilter:
    def __init__(self, min_cutoff: float = 1.0, beta: float = 0.0, d_cutoff: float = 1.0) -> None:
        if min_cutoff <= 0 or d_cutoff <= 0:
            raise ValueError("cutoff frequencies must be positive")
        if beta < 0:
            raise ValueError("beta must be non-negative")
        self.min_cutoff = min_cutoff
        self.beta = beta
        self.d_cutoff = d_cutoff
        self.reset()

    def reset(self) -> None:
        self._t: float | None = None
        self._x = 0.0
        self._dx = 0.0

    @staticmethod
    def _alpha(cutoff: float, dt: float) -> float:
        tau = 1.0 / (2.0 * math.pi * cutoff)
        return 1.0 / (1.0 + tau / dt)

    def __call__(self, t: float, x: float) -> float:
        """Filter one sample. NaN input returns NaN and leaves the state untouched."""
        if x is None or math.isnan(x):
            return math.nan
        if self._t is None:
            self._t, self._x = t, x
            return x
        dt = t - self._t
        if dt <= 0:
            return self._x
        dx = (x - self._x) / dt
        a_d = self._alpha(self.d_cutoff, dt)
        self._dx = a_d * dx + (1.0 - a_d) * self._dx
        cutoff = self.min_cutoff + self.beta * abs(self._dx)
        a = self._alpha(cutoff, dt)
        self._x = a * x + (1.0 - a) * self._x
        self._t = t
        return self._x


def smooth_signal(t: np.ndarray, x: np.ndarray, min_cutoff: float, beta: float) -> np.ndarray:
    if len(t) != len(x):
        raise ValueError(f"t and x have different lengths ({len(t)} vs {len(x)})")
    f = OneEuroFilter(min_cutoff=min_cutoff, beta=beta)
    return np.array([f(float(ti), float(xi)) for ti, xi in zip(t, x)], dtype=float)
