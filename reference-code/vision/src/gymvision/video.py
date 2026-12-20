"""Reading video files frame by frame.

Phone rotation metadata is always applied (CAP_PROP_ORIENTATION_AUTO = 1), so a portrait phone clip comes out
upright. Every `rotate` argument here is an *extra* clockwise rotation on top of that, for files whose metadata
is missing or wrong.
"""

from __future__ import annotations

import math
import sys
from collections.abc import Iterator
from pathlib import Path

import cv2
import numpy as np

ROTATIONS = {
    0: None,
    90: cv2.ROTATE_90_CLOCKWISE,
    180: cv2.ROTATE_180,
    270: cv2.ROTATE_90_COUNTERCLOCKWISE,
}


DEFAULT_FPS = 30.0


def _open(path: str | Path) -> cv2.VideoCapture:
    cap = cv2.VideoCapture(str(path))
    if not cap.isOpened():
        raise FileNotFoundError(f"cannot open video: {path}")
    cap.set(cv2.CAP_PROP_ORIENTATION_AUTO, 1)  # respect the phone's rotation metadata, whatever the build default
    return cap


def _fps(cap: cv2.VideoCapture, path: str | Path) -> float:
    fps = cap.get(cv2.CAP_PROP_FPS)
    if not (math.isfinite(fps) and fps > 0):
        print(f"warning: {path}: no usable fps in the metadata ({fps}); assuming {DEFAULT_FPS:g}", file=sys.stderr)
        return DEFAULT_FPS
    return fps


def video_fps(path: str | Path) -> float:
    cap = _open(path)
    try:
        return _fps(cap, path)
    finally:
        cap.release()


def _check_rotate(rotate: int) -> None:
    if rotate not in ROTATIONS:
        raise ValueError(f"rotate must be one of {sorted(ROTATIONS)}, got {rotate}")


def prepare_frame(frame: np.ndarray, rotate: int = 0, max_side: int | None = None) -> np.ndarray:
    """Downscale so the long side is at most `max_side`, then rotate clockwise by `rotate` degrees.

    Downscaling first makes the rotation cheaper (4K phone video). Returns `frame` itself if nothing changes.
    """
    _check_rotate(rotate)
    h, w = frame.shape[:2]
    if max_side and max(h, w) > max_side:
        scale = max_side / max(h, w)
        frame = cv2.resize(frame, (round(w * scale), round(h * scale)), interpolation=cv2.INTER_AREA)
    if ROTATIONS[rotate] is not None:
        frame = cv2.rotate(frame, ROTATIONS[rotate])
    return frame


def iter_frames(path: str | Path, rotate: int = 0) -> Iterator[tuple[float, np.ndarray]]:
    """Yield (index / fps seconds, BGR frame), upright per the file's metadata, then rotated clockwise by `rotate`."""
    _check_rotate(rotate)
    cap = _open(path)
    fps = _fps(cap, path)
    try:
        index = 0
        while True:
            ok, frame = cap.read()
            if not ok:
                break
            yield index / fps, prepare_frame(frame, rotate)
            index += 1
    finally:
        cap.release()
