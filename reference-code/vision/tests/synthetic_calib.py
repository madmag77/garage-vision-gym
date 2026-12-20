"""Synthetic ChArUco detections: board corners seen through the virtual cameras, for calibration tests."""

from __future__ import annotations

import itertools

import cv2
import numpy as np

from gymvision.calib.board import BoardSpec
from gymvision.calib.intrinsics import MIN_CORNERS, Detection


def _inside(uv, size):
    w, h = size
    with np.errstate(invalid="ignore"):
        return np.isfinite(uv).all(axis=1) & (uv[:, 0] >= 0) & (uv[:, 0] < w) & (uv[:, 1] >= 0) & (uv[:, 1] < h)


def board_views(camera, spec=BoardSpec(), depth=0.45, grid=(4, 6), tilt_deg=25.0, noise_px=0.2, seed=0):
    """The board held `depth` metres from `camera` (the A4 board is held close), centred on each cell of a grid over
    the image and tilted in turn, as in an intrinsics session; one Detection per pose that shows at least MIN_CORNERS
    corners."""
    rng = np.random.default_rng(seed)
    corners = spec.board().getChessboardCorners().astype(float)
    center = corners.mean(axis=0)
    w, h = camera.size
    out = []
    for i, (gx, gy) in enumerate(itertools.product(range(grid[0]), range(grid[1]))):
        uv = np.array([[(gx + 0.5) / grid[0] * w, (gy + 0.5) / grid[1] * h]])
        ray = np.append(camera.normalize(uv)[0], 1.0)
        rvec = np.radians([tilt_deg * (-1) ** i, tilt_deg * (-1) ** (i // 2), 5.0 * (i % 3)])
        R, _ = cv2.Rodrigues(rvec)
        t = ray / np.linalg.norm(ray) * depth - R @ center
        img, _ = cv2.projectPoints(corners, rvec, t, camera.K, camera.dist)
        img = img.reshape(-1, 2) + rng.normal(0.0, noise_px, (len(corners), 2))
        keep = _inside(img, camera.size)
        if keep.sum() >= MIN_CORNERS:
            out.append(Detection(np.flatnonzero(keep), img[keep]))
    return out


def stereo_views(side, front, spec=BoardSpec(), n=15, noise_px=0.3, seed=1):
    """The board held near the lifting spot, turned half-way between the two cameras, seen by both at once."""
    rng = np.random.default_rng(seed)
    corners = spec.board().getChessboardCorners().astype(float)
    local = corners - corners.mean(axis=0)
    out = []
    for _ in range(n):
        center = np.array([0.3, 0.45, 1.0]) + rng.uniform(-0.1, 0.1, 3)
        normal = sum((cam.center - center) / np.linalg.norm(cam.center - center) for cam in (side, front))
        normal = normal / np.linalg.norm(normal) + rng.normal(0.0, 0.15, 3)
        normal /= np.linalg.norm(normal)
        x_axis = np.cross([0.0, 0.0, 1.0], normal)
        x_axis /= np.linalg.norm(x_axis)
        y_axis = np.cross(normal, x_axis)
        X = center + local @ np.column_stack([x_axis, y_axis, normal]).T
        pair = []
        for cam in (side, front):
            uv = cam.project(X) + rng.normal(0.0, noise_px, (len(X), 2))
            keep = _inside(uv, cam.size)
            pair.append(Detection(np.flatnonzero(keep), uv[keep]))
        if min(len(d.ids) for d in pair) >= MIN_CORNERS:
            out.append(tuple(pair))
    return out
