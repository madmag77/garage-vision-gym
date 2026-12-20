"""Per frame: triangulate the side and front poses when allowed, filter, and give the signal values per body side,
from 3D where valid and from the 2D side view otherwise (spec §7 fallback)."""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from gymvision.filters import OneEuroFilter
from gymvision.fusion.camera import CameraModel
from gymvision.fusion.triangulate import triangulate
from gymvision.keypoints import N_KEYPOINTS
from gymvision.signals import SIDES, side_values

NOBODY_2D = np.full((N_KEYPOINTS, 3), np.nan)


class KeypointFilter3D:
    """One-Euro filter per joint coordinate (metres; beta per m/s).

    A missing joint (NaN) comes out NaN and keeps its filter state; one missing for longer than `reset_seconds`
    starts afresh, so it does not glide in from where it was last seen. Defaults favour low lag: the exercise signal
    is smoothed again before counting.
    """

    def __init__(self, min_cutoff: float = 3.0, beta: float = 1.0, reset_seconds: float = 0.5) -> None:
        self.min_cutoff, self.beta, self.reset_seconds = min_cutoff, beta, reset_seconds
        self.reset()

    def reset(self) -> None:
        self._filters = [[OneEuroFilter(self.min_cutoff, self.beta) for _ in range(3)] for _ in range(N_KEYPOINTS)]
        self._seen = np.full(N_KEYPOINTS, -math.inf)

    def __call__(self, t: float, kps3d: np.ndarray) -> np.ndarray:
        out = np.array(kps3d, dtype=float, copy=True)
        for j in range(N_KEYPOINTS):
            if not np.isfinite(out[j, :3]).all():
                out[j, :3] = np.nan
                continue
            if t - self._seen[j] > self.reset_seconds:
                for f in self._filters[j]:
                    f.reset()
            self._seen[j] = t
            out[j, :3] = [f(t, float(x)) for f, x in zip(self._filters[j], out[j, :3])]
        return out


@dataclass(frozen=True)
class FusedFrame:
    t: float
    values: dict[str, tuple[float, float]]  # side_values() of the frame, per side from 3D or 2D
    sources: dict[str, str]  # per side: "3d" or "2d"
    kps3d: np.ndarray | None  # (26, 4) filtered 3D keypoints, None when not triangulated


class Fuser:
    """`cameras` holds the calibrated "side" and "front" CameraModels (None: no calibration, 2D only)."""

    def __init__(
        self,
        cameras: dict[str, CameraModel] | None,
        min_conf: float = 0.3,
        max_reproj_px: float = 20.0,
        keypoint_filter: KeypointFilter3D | None = None,
        assist_conf: float = 0.05,
    ) -> None:
        self.cameras = cameras
        self.min_conf = min_conf
        self.max_reproj_px = max_reproj_px
        self.assist_conf = assist_conf
        self._filter = keypoint_filter if keypoint_filter is not None else KeypointFilter3D()

    def reset(self) -> None:
        self._filter.reset()

    def fuse(
        self,
        t: float,
        signal: str,
        use_3d: bool,
        side_kps: np.ndarray | None,
        front_kps: np.ndarray | None,
        both_sides: bool = False,
    ) -> FusedFrame:
        """both_sides (sides: each exercises): the far side, which the side camera sees only weakly, is triangulated
        too, with the front view's position and the side view's weak estimate for depth (triangulate's assist_conf)."""
        values2d = side_values(NOBODY_2D if side_kps is None else side_kps, signal)
        kps3d = None
        if use_3d and self.cameras is not None and side_kps is not None and front_kps is not None:
            raw = triangulate(
                [self.cameras["side"], self.cameras["front"]],
                [side_kps, front_kps],
                self.min_conf,
                self.max_reproj_px,
                assist_conf=self.assist_conf if both_sides else None,
            )
            kps3d = self._filter(t, raw)
        values3d = side_values(kps3d, signal) if kps3d is not None else None
        values: dict[str, tuple[float, float]] = {}
        sources: dict[str, str] = {}
        for s in SIDES:
            if values3d is not None and values3d[s][1] >= self.min_conf:
                values[s], sources[s] = values3d[s], "3d"
            else:
                values[s], sources[s] = values2d[s], "2d"
        return FusedFrame(t, values, sources, kps3d)
