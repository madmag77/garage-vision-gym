"""The constant time offset between two cameras, from a movement both of them saw."""

from __future__ import annotations

import numpy as np


def _z(x: np.ndarray) -> np.ndarray:
    s = x.std()
    return (x - x.mean()) / s if s > 0 else x * 0.0


def estimate_time_offset(
    t_ref: np.ndarray,
    y_ref: np.ndarray,
    t_other: np.ndarray,
    y_other: np.ndarray,
    max_offset_s: float = 0.25,
    step_s: float = 0.0005,
    grid_s: float = 0.005,
) -> tuple[float, float]:
    """(seconds to add to `other`'s timestamps so its movement lines up with `ref`'s, correlation at that offset).

    y is the same movement seen by each camera, in any units (e.g. a wrist's image height): the derivatives are
    correlated, so scale and offset don't matter. NaN samples are ignored. The offset is refined to below step_s by a
    parabola through the correlation peak.

    Each stream is linearly interpolated onto a grid_s grid, so its derivative is a staircase that steps at the
    camera's frame times; correlating staircases biases the offset towards whole frame steps (7.5 ms off on 30 fps
    data). Both derivatives are therefore smoothed with a moving average one frame long (7 samples at 30 fps on the
    5 ms grid) before they are correlated.

    Raises ValueError when the correlation peaks at either end of the +-max_offset_s search window: the true offset
    is then probably beyond it, and the edge value (often still with a high correlation) would be wrong."""
    a = np.isfinite(y_ref)
    b = np.isfinite(y_other)
    t_ref, y_ref, t_other, y_other = t_ref[a], y_ref[a], t_other[b], y_other[b]
    lo = max(t_ref[0], t_other[0] + max_offset_s)
    hi = min(t_ref[-1], t_other[-1] - max_offset_s)
    if hi - lo < 2.0:
        raise ValueError(f"the recordings overlap for {max(hi - lo, 0.0):.1f} s; need at least 2 s of movement")
    grid = np.arange(lo, hi, grid_s)
    frame_s = max(float(np.median(np.diff(t_ref))), float(np.median(np.diff(t_other))))
    n = max(1, round(frame_s / grid_s))

    def slope(t: np.ndarray, y: np.ndarray, at: np.ndarray) -> np.ndarray:
        return _z(np.convolve(np.gradient(np.interp(at, t, y)), np.ones(n) / n, mode="same"))

    ref = slope(t_ref, y_ref, grid)
    offsets = np.arange(-max_offset_s, max_offset_s + step_s / 2, step_s)
    scores = np.array([np.mean(ref * slope(t_other, y_other, grid - d)) for d in offsets])
    i = int(np.argmax(scores))
    if i in (0, len(scores) - 1):
        raise ValueError(
            f"the best match is at the edge of the +-{max_offset_s:.2f} s search window ({offsets[i]:+.3f} s, "
            f"correlation {scores[i]:.2f}): the cameras' clocks are probably further apart than that. Check that both "
            "clocks are synced (chrony) and that the two recordings are of the same moment"
        )
    delta = 0.0
    denom = scores[i - 1] - 2 * scores[i] + scores[i + 1]
    if denom != 0:
        delta = 0.5 * (scores[i - 1] - scores[i + 1]) / denom * step_s
    return float(offsets[i] + delta), float(scores[i])
