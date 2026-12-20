import dataclasses

import cv2
import numpy as np
import pytest

from gymvision.counter import Rep
from gymvision.overlay import render_overlay
from gymvision.pipeline import CountResult

from synthetic import sequence_for_signal


def make_video(path, n=12, size=(64, 48), fps=30.0):
    w, h = size
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"MJPG"), fps, (w, h))
    for _ in range(n):
        writer.write(np.zeros((h, w, 3), np.uint8))
    writer.release()
    return path


def _sequence(width, height, n=12):
    """The synthetic fixture is 1080x1920; rescale it to the frame size extraction would have produced."""
    t = np.arange(n) / 30.0
    seq = sequence_for_signal("knee_angle", t, np.full(n, 120.0))
    kps = seq.kps.copy()
    kps[:, :, 0] *= width / seq.width
    kps[:, :, 1] *= height / seq.height
    return dataclasses.replace(seq, kps=kps, width=width, height=height)


RESULT = CountResult(exercise="squat", reps=(Rep(1, 0.0, 0.1, 0.2, 80.0, False),))


def _read_frames(path):
    cap = cv2.VideoCapture(str(path))
    shapes = []
    while True:
        ok, frame = cap.read()
        if not ok:
            break
        shapes.append(frame.shape[:2])
    cap.release()
    return shapes


def test_render_overlay_writes_every_frame(tmp_path):
    video = make_video(tmp_path / "clip.avi")
    out = tmp_path / "out.avi"
    assert render_overlay(video, _sequence(64, 48), RESULT, out) == 12
    shapes = _read_frames(out)
    assert len(shapes) == 12
    assert set(shapes) == {(48, 64)}


def test_render_overlay_matches_a_downscaled_extraction(tmp_path):
    video = make_video(tmp_path / "clip.avi", size=(128, 96))
    out = tmp_path / "out.avi"
    assert render_overlay(video, _sequence(64, 48), RESULT, out) == 12
    assert set(_read_frames(out)) == {(48, 64)}


def test_render_overlay_rejects_a_different_aspect_ratio(tmp_path):
    video = make_video(tmp_path / "clip.avi", size=(64, 48))
    with pytest.raises(ValueError, match="--rotate"):
        render_overlay(video, _sequence(48, 64), RESULT, tmp_path / "out.avi")


def test_render_overlay_with_matching_rotation(tmp_path):
    video = make_video(tmp_path / "clip.avi", size=(64, 48))
    out = tmp_path / "out.avi"
    assert render_overlay(video, _sequence(48, 64), RESULT, out, rotate=90) == 12
    assert set(_read_frames(out)) == {(64, 48)}


def test_render_overlay_fails_if_the_writer_cannot_open(tmp_path):
    video = make_video(tmp_path / "clip.avi")
    with pytest.raises(OSError, match="cannot open video writer"):
        render_overlay(video, _sequence(64, 48), RESULT, tmp_path / "no-such-dir" / "out.avi")
