"""Render the skeleton and a running rep count on top of the source video."""

from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np

from gymvision.keypoints import KP, SKELETON_EDGES, KeypointSequence
from gymvision.pipeline import CountResult
from gymvision.video import iter_frames, video_fps

EDGES = [(KP[a], KP[b]) for a, b in SKELETON_EDGES]


def draw_skeleton(frame: np.ndarray, kps: np.ndarray, min_conf: float = 0.3) -> None:
    for a, b in EDGES:
        if kps[a, 2] >= min_conf and kps[b, 2] >= min_conf:
            p1 = (int(kps[a, 0]), int(kps[a, 1]))
            p2 = (int(kps[b, 0]), int(kps[b, 1]))
            cv2.line(frame, p1, p2, (0, 255, 0), 3)
    for x, y, c in kps:
        if c >= min_conf:
            cv2.circle(frame, (int(x), int(y)), 5, (0, 0, 255), -1)


def _check_aspect(frame: np.ndarray, seq: KeypointSequence, rotate: int, tolerance: float = 0.01) -> None:
    """Keypoints only line up if the video frame has the shape extraction saw (up to a uniform scale)."""
    h, w = frame.shape[:2]
    frame_aspect, seq_aspect = w / h, seq.width / seq.height
    if abs(frame_aspect / seq_aspect - 1.0) > tolerance:
        raise ValueError(
            f"video frame is {w}x{h} after --rotate {rotate}, but the keypoints are for "
            f"{seq.width}x{seq.height} (aspect {frame_aspect:.3f} vs {seq_aspect:.3f}); "
            "extract and overlay probably used a different --rotate"
        )


def render_overlay(
    video: str | Path,
    seq: KeypointSequence,
    result: CountResult,
    out_path: str | Path,
    rotate: int = 0,
    min_conf: float = 0.3,
) -> int:
    """Write an overlay video (.avi = MJPG, anything else = mp4v). Returns frames written."""
    rep_ends = [r.t_end for r in result.reps if not r.partial]  # same meaning as result.count
    fourcc = "MJPG" if Path(out_path).suffix.lower() == ".avi" else "mp4v"
    writer = None
    written = 0
    try:
        for i, (_, frame) in enumerate(iter_frames(video, rotate)):
            if i >= len(seq):
                break
            if writer is None:
                _check_aspect(frame, seq, rotate)
            if (frame.shape[1], frame.shape[0]) != (seq.width, seq.height):  # extraction downscaled
                frame = cv2.resize(frame, (seq.width, seq.height), interpolation=cv2.INTER_AREA)
            if writer is None:
                h, w = frame.shape[:2]
                writer = cv2.VideoWriter(str(out_path), cv2.VideoWriter_fourcc(*fourcc), video_fps(video), (w, h))
                if not writer.isOpened():
                    raise OSError(f"cannot open video writer for {out_path} ({fourcc}, {w}x{h})")
            draw_skeleton(frame, seq.kps[i], min_conf)
            done = sum(1 for t_end in rep_ends if t_end <= seq.t[i])
            cv2.putText(
                frame, f"{result.exercise}  reps: {done}", (20, 60), cv2.FONT_HERSHEY_SIMPLEX, 1.5, (255, 255, 255), 3
            )
            writer.write(frame)
            written += 1
    finally:
        if writer is not None:
            writer.release()
    return written
