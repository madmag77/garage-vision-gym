"""Lens calibration of one camera (focal length, centre, distortion) from ChArUco board views."""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from gymvision.calib.board import BoardSpec

MIN_CORNERS = 6  # corners for a view to be used
MAX_INTRINSICS_RMS_PX = 0.8
MIN_VIEWS = 12
MIN_COVERAGE = 0.7  # fraction of COVERAGE_GRID cells with at least one detected corner
COVERAGE_GRID = (4, 6)  # cells across x down a portrait frame
MODELS = {"standard": 0, "rational": cv2.CALIB_RATIONAL_MODEL}  # rational: 8 coefficients, for the wide lens
N_DIST = {"standard": 5, "rational": 8}  # k1 k2 p1 p2 k3 (+ k4 k5 k6)


@dataclass(frozen=True, eq=False)
class Detection:
    ids: np.ndarray  # (M,) ChArUco corner ids
    corners: np.ndarray  # (M, 2) pixels


def detect_charuco(image: np.ndarray, spec: BoardSpec) -> Detection | None:
    """The board's corners in an image, or None if fewer than MIN_CORNERS are found."""
    gray = image if image.ndim == 2 else cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    corners, ids, _, _ = cv2.aruco.CharucoDetector(spec.board()).detectBoard(gray)
    if ids is None or len(ids) < MIN_CORNERS:
        return None
    return Detection(ids.ravel().astype(int), corners.reshape(-1, 2).astype(float))


def object_points(spec: BoardSpec, ids) -> np.ndarray:
    """(M, 3) board-frame positions (metres) of the given corner ids."""
    return spec.board().getChessboardCorners()[np.asarray(ids, dtype=int)].astype(float)


@dataclass(frozen=True, eq=False)
class Intrinsics:
    camera: str
    K: np.ndarray
    dist: np.ndarray
    size: tuple[int, int]  # (width, height) of the upright frame
    rms_px: float
    views: int
    coverage: float
    model: str = "standard"

    def to_dict(self) -> dict:
        return {
            "model": self.model,
            "image_size": list(self.size),
            "K": np.asarray(self.K).tolist(),
            "dist": np.asarray(self.dist).ravel().tolist(),
            "rms_px": round(float(self.rms_px), 4),
            "views": int(self.views),
            "coverage": round(float(self.coverage), 3),
        }

    @classmethod
    def from_dict(cls, camera: str, d: dict) -> Intrinsics:
        return cls(
            camera, np.array(d["K"], dtype=float), np.array(d["dist"], dtype=float), tuple(d["image_size"]),
            float(d["rms_px"]), int(d["views"]), float(d["coverage"]), d.get("model", "standard"),
        )  # fmt: skip

    def save(self, path: str | Path) -> None:
        Path(path).write_text(json.dumps({"camera": self.camera, **self.to_dict()}, indent=2))

    @classmethod
    def load(cls, path: str | Path) -> Intrinsics:
        d = json.loads(Path(path).read_text())
        return cls.from_dict(d["camera"], d)


def coverage(detections: Sequence[Detection], size: tuple[int, int], grid: tuple[int, int] = COVERAGE_GRID) -> float:
    """Fraction of the grid's cells over the image where at least one corner was seen. A wide lens is only
    calibrated where the board went, so the edges and corners must be covered."""
    w, h = size
    hit = np.zeros(grid, dtype=bool)
    for d in detections:
        gx = np.clip((d.corners[:, 0] / w * grid[0]).astype(int), 0, grid[0] - 1)
        gy = np.clip((d.corners[:, 1] / h * grid[1]).astype(int), 0, grid[1] - 1)
        hit[gx, gy] = True
    return float(hit.mean())


def calibrate_intrinsics(
    camera: str, detections: Sequence[Detection], spec: BoardSpec, size: tuple[int, int], model: str = "standard"
) -> Intrinsics:
    if model not in MODELS:
        raise ValueError(f"unknown lens model {model!r}; expected one of {', '.join(MODELS)}")
    usable = [d for d in detections if len(d.ids) >= MIN_CORNERS]
    if len(usable) < 4:
        raise ValueError(f"{camera}: only {len(usable)} usable board views; need at least 4 (aim for {MIN_VIEWS}+)")
    obj = [object_points(spec, d.ids).astype(np.float32).reshape(-1, 1, 3) for d in usable]
    img = [d.corners.astype(np.float32).reshape(-1, 1, 2) for d in usable]
    rms, K, dist, _, _ = cv2.calibrateCamera(obj, img, tuple(int(x) for x in size), None, None, flags=MODELS[model])
    dist = dist.ravel()[: N_DIST[model]]  # OpenCV 5 returns 14 coefficients; the rest are zero for these models
    return Intrinsics(camera, K, dist, tuple(size), float(rms), len(usable), coverage(usable, size), model)


def check_intrinsics(intr: Intrinsics) -> list[str]:
    """Quality-gate failures; empty when the calibration is good enough to use."""
    problems = []
    if intr.rms_px > MAX_INTRINSICS_RMS_PX:
        problems.append(f"reprojection error {intr.rms_px:.2f} px > {MAX_INTRINSICS_RMS_PX} px")
    if intr.views < MIN_VIEWS:
        problems.append(f"only {intr.views} board views (< {MIN_VIEWS})")
    if intr.coverage < MIN_COVERAGE:
        problems.append(
            f"board seen in {intr.coverage:.0%} of the image (< {MIN_COVERAGE:.0%}): hold it near the edges and corners"
        )
    return problems
