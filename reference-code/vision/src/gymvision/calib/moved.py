"""Has a camera moved since it was calibrated? Compare a live frame with the frame saved at calibration time."""

from __future__ import annotations

import math
from dataclasses import dataclass

import cv2
import numpy as np


@dataclass(frozen=True)
class MoveCheck:
    moved: bool | None  # None: too few matching features to tell (lights off, scene changed a lot)
    shift_px: float  # how far the image moved: the largest movement of its four corners
    rotation_deg: float
    matches: int  # RANSAC inliers


def _gray(image: np.ndarray) -> np.ndarray:
    return image if image.ndim == 2 else cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)


def check_camera_moved(
    reference: np.ndarray,
    current: np.ndarray,
    max_shift_px: float = 4.0,
    max_rotation_deg: float = 0.5,
    min_matches: int = 40,
) -> MoveCheck:
    """ORB features matched between the two frames, a RANSAC similarity transform between them; moved when one of
    the image's four corners moved more than max_shift_px under it (a shift, a turn, or a scale change: a camera
    pushed ~8 cm along its axis scales the view ~3% and moves the corners ~30 px while the centre stays put) or the
    image turned more than max_rotation_deg. People and plates that moved are outliers to RANSAC; the walls and the
    floor carry the estimate. Raises ValueError when the frames differ in resolution (or orientation)."""
    g1, g2 = _gray(reference), _gray(current)
    if g1.shape != g2.shape:
        h1, w1 = g1.shape
        h2, w2 = g2.shape
        raise ValueError(
            f"the reference frame is {w1}x{h1} but the camera gives {w2}x{h2}: different resolution or rotation, "
            "so it can't be compared; check the camera's mode and --*-rotate, or recalibrate"
        )
    orb = cv2.ORB_create(2000)
    k1, d1 = orb.detectAndCompute(g1, None)
    k2, d2 = orb.detectAndCompute(g2, None)
    if d1 is None or d2 is None:
        return MoveCheck(None, math.nan, math.nan, 0)
    matches = cv2.BFMatcher(cv2.NORM_HAMMING, crossCheck=True).match(d1, d2)
    if len(matches) < min_matches:
        return MoveCheck(None, math.nan, math.nan, len(matches))
    src = np.float32([k1[m.queryIdx].pt for m in matches])
    dst = np.float32([k2[m.trainIdx].pt for m in matches])
    A, inliers = cv2.estimateAffinePartial2D(src, dst, method=cv2.RANSAC, ransacReprojThreshold=3.0)
    n_in = int(inliers.sum()) if inliers is not None else 0
    if A is None or n_in < min_matches:
        return MoveCheck(None, math.nan, math.nan, n_in)
    h, w = g1.shape
    corners = np.array([[0.0, 0.0], [w, 0.0], [0.0, h], [w, h]])
    shift = float(np.linalg.norm(corners @ A[:, :2].T + A[:, 2] - corners, axis=1).max())
    rotation = math.degrees(math.atan2(A[1, 0], A[0, 0]))
    return MoveCheck(shift > max_shift_px or abs(rotation) > max_rotation_deg, shift, rotation, n_in)
