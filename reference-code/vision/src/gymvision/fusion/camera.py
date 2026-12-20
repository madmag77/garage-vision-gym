"""A calibrated camera: OpenCV pinhole model with lens distortion, projection and undistortion."""

from __future__ import annotations

import math
from dataclasses import dataclass

import cv2
import numpy as np

UNDISTORT_CRITERIA = (cv2.TERM_CRITERIA_COUNT | cv2.TERM_CRITERIA_EPS, 50, 1e-10)


@dataclass(frozen=True, eq=False)
class CameraModel:
    """One camera. World -> camera is X_cam = R @ X + t (OpenCV axes: x right, y down, z forward). Pixels are in the
    upright frame of `size` (width, height) that pose runs on, so a camera mounted in portrait is calibrated and used
    after the rotation."""

    name: str
    K: np.ndarray
    dist: np.ndarray
    R: np.ndarray
    t: np.ndarray
    size: tuple[int, int]

    def __post_init__(self) -> None:
        object.__setattr__(self, "K", np.asarray(self.K, dtype=float).reshape(3, 3))
        object.__setattr__(self, "dist", np.asarray(self.dist, dtype=float).ravel())
        object.__setattr__(self, "R", np.asarray(self.R, dtype=float).reshape(3, 3))
        object.__setattr__(self, "t", np.asarray(self.t, dtype=float).reshape(3))
        object.__setattr__(self, "size", (int(self.size[0]), int(self.size[1])))

    @property
    def P(self) -> np.ndarray:
        """3x4 [R | t]: projection to normalised (undistorted) image coordinates."""
        return np.hstack([self.R, self.t[:, None]])

    @property
    def center(self) -> np.ndarray:
        return -self.R.T @ self.t

    def to_camera(self, X: np.ndarray) -> np.ndarray:
        return np.asarray(X, dtype=float).reshape(-1, 3) @ self.R.T + self.t

    def project(self, X: np.ndarray) -> np.ndarray:
        """(N, 3) world points -> (N, 2) pixels, with lens distortion. Points behind the camera give NaN."""
        X = np.ascontiguousarray(np.asarray(X, dtype=float).reshape(-1, 3))
        rvec, _ = cv2.Rodrigues(self.R)
        uv, _ = cv2.projectPoints(X, rvec, self.t, self.K, self.dist)
        uv = uv.reshape(-1, 2)
        uv[self.to_camera(X)[:, 2] <= 0] = np.nan
        return uv

    def normalize(self, uv: np.ndarray) -> np.ndarray:
        """(N, 2) pixels -> (N, 2) undistorted normalised coordinates (x/z, y/z in the camera frame)."""
        pts = np.ascontiguousarray(np.asarray(uv, dtype=float).reshape(-1, 1, 2))
        # OpenCV 5: undistortPoints takes the criteria itself (undistortPointsIter is gone in 5.0.0.93)
        return cv2.undistortPoints(pts, self.K, self.dist, None, None, None, UNDISTORT_CRITERIA).reshape(-1, 2)


def look_at(position, target, up=(0.0, 0.0, 1.0)) -> tuple[np.ndarray, np.ndarray]:
    """(R, t) of a camera at `position` looking at `target`, image x horizontal (no roll). World z is up."""
    c = np.asarray(position, dtype=float)
    forward = np.asarray(target, dtype=float) - c
    forward /= np.linalg.norm(forward)
    right = np.cross(forward, np.asarray(up, dtype=float))
    right /= np.linalg.norm(right)
    down = np.cross(forward, right)
    R = np.stack([right, down, forward])
    return R, -R @ c


def field_of_view(camera: CameraModel) -> tuple[float, float]:
    """(horizontal, vertical) field of view in degrees through the principal point, lens distortion included."""
    w, h = camera.size
    cx, cy = camera.K[0, 2], camera.K[1, 2]
    xy = camera.normalize(np.array([[0.0, cy], [w - 1.0, cy], [cx, 0.0], [cx, h - 1.0]]))
    horizontal = math.degrees(math.atan(xy[1, 0]) - math.atan(xy[0, 0]))
    vertical = math.degrees(math.atan(xy[3, 1]) - math.atan(xy[2, 1]))
    return horizontal, vertical
