"""Video file -> KeypointSequence for the main person."""

from __future__ import annotations

from pathlib import Path

import numpy as np

from gymvision.keypoints import N_KEYPOINTS, KeypointSequence
from gymvision.pose import PoseEstimator, select_main_person
from gymvision.video import iter_frames, prepare_frame


def extract_keypoints(
    video: str | Path,
    estimator: PoseEstimator,
    rotate: int = 0,
    min_conf: float = 0.3,
    max_side: int | None = 1920,
) -> KeypointSequence:
    """Keypoints are in the coordinates of the (possibly downscaled) frame; width/height say which."""
    times: list[float] = []
    rows: list[np.ndarray] = []
    width = height = 0
    for t, raw in iter_frames(video):
        frame = prepare_frame(raw, rotate, max_side)
        height, width = frame.shape[:2]
        keypoints, scores = estimator(frame)
        person = select_main_person(keypoints, scores, min_conf)
        times.append(t)
        rows.append(person if person is not None else np.full((N_KEYPOINTS, 3), np.nan))
    if not times:
        raise ValueError(f"video has no frames: {video}")
    return KeypointSequence(t=np.array(times), kps=np.stack(rows), width=width, height=height, source=Path(video).name)
