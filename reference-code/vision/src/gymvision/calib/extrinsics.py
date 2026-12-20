"""Where the front camera is relative to the side camera, from board views both cameras saw at once."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import cv2
import numpy as np

from gymvision.calib.board import BoardSpec
from gymvision.calib.intrinsics import MIN_CORNERS, Detection, Intrinsics, object_points

MAX_EXTRINSICS_RMS_PX = 1.5
MIN_PAIRS = 8


@dataclass(frozen=True, eq=False)
class Extrinsics:
    R: np.ndarray  # front camera from side camera: X_front = R @ X_side + t (metres)
    t: np.ndarray
    rms_px: float
    pairs: int


def _dist8(dist: np.ndarray) -> np.ndarray:
    """Distortion as 8 rational-model coefficients (the standard model's 5 padded with zeros)."""
    out = np.zeros(8)
    d = np.asarray(dist, dtype=float).ravel()[:8]
    out[: len(d)] = d
    return out


def calibrate_extrinsics(
    side: Intrinsics, front: Intrinsics, pairs: Sequence[tuple[Detection, Detection]], spec: BoardSpec
) -> Extrinsics:
    """stereoCalibrate with both lenses fixed, on the corners each pair of simultaneous views has in common."""
    obj, img_side, img_front = [], [], []
    for ds, df in pairs:
        common, i_s, i_f = np.intersect1d(ds.ids, df.ids, return_indices=True)
        if len(common) < MIN_CORNERS:
            continue
        obj.append(object_points(spec, common).astype(np.float32).reshape(-1, 1, 3))
        img_side.append(ds.corners[i_s].astype(np.float32).reshape(-1, 1, 2))
        img_front.append(df.corners[i_f].astype(np.float32).reshape(-1, 1, 2))
    if len(obj) < 3:
        raise ValueError(f"only {len(obj)} views show {MIN_CORNERS}+ corners in both cameras; need 3 or more")
    flags = cv2.CALIB_FIX_INTRINSIC | cv2.CALIB_RATIONAL_MODEL
    rms, _, _, _, _, R, T, _, _ = cv2.stereoCalibrate(
        obj, img_side, img_front, side.K, _dist8(side.dist), front.K, _dist8(front.dist), tuple(side.size),
        flags=flags,
    )  # fmt: skip
    return Extrinsics(np.asarray(R, dtype=float), np.asarray(T, dtype=float).ravel(), float(rms), len(obj))


def check_extrinsics(ext: Extrinsics) -> list[str]:
    problems = []
    if ext.rms_px > MAX_EXTRINSICS_RMS_PX:
        problems.append(f"stereo reprojection error {ext.rms_px:.2f} px > {MAX_EXTRINSICS_RMS_PX} px")
    if ext.pairs < MIN_PAIRS:
        problems.append(f"only {ext.pairs} simultaneous board pairs (< {MIN_PAIRS})")
    return problems
