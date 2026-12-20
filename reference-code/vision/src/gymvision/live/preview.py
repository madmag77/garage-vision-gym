"""The live preview: a small JPEG of the camera frame with the lifter's skeleton (spec §7)."""

from __future__ import annotations

import cv2
import numpy as np

from gymvision.overlay import draw_skeleton


def render_preview(image: np.ndarray, person: np.ndarray | None, height: int = 640, quality: int = 70) -> bytes:
    h, w = image.shape[:2]
    scale = height / h
    small = cv2.resize(image, (round(w * scale), height), interpolation=cv2.INTER_AREA)
    if person is not None:
        kps = np.array(person, dtype=float, copy=True)
        kps[:, :2] *= scale
        draw_skeleton(small, kps)
    ok, buf = cv2.imencode(".jpg", small, [cv2.IMWRITE_JPEG_QUALITY, quality])
    if not ok:
        raise RuntimeError("JPEG encoding failed")
    return buf.tobytes()
