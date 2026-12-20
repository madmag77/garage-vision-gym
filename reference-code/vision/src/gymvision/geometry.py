"""2D geometry helpers."""

from __future__ import annotations

import numpy as np


def angle_deg(a, b, c) -> np.ndarray:
    """Interior angle at b (degrees, 0..180) between segments b->a and b->c.

    Inputs are (..., 2) arrays. Zero-length segments or NaN coordinates give NaN.
    """
    a, b, c = (np.asarray(p, dtype=float) for p in (a, b, c))
    v1 = a - b
    v2 = c - b
    n1 = np.linalg.norm(v1, axis=-1)
    n2 = np.linalg.norm(v2, axis=-1)
    with np.errstate(invalid="ignore", divide="ignore"):
        cos = np.sum(v1 * v2, axis=-1) / (n1 * n2)
    angle = np.degrees(np.arccos(np.clip(cos, -1.0, 1.0)))
    return np.where((n1 > 0) & (n2 > 0), angle, np.nan)
