"""A rep done by someone much bigger in the side camera's image than a lifter at the rack is rejected as "too_close":
once a lifter standing right in front of the side camera (the head out of the frame, the torso filling it)
was counted a squat from the keypoints of a half-seen body. Every real rep of seven exercises (
live-like pose) had a torso 0.19-0.25 of the image height; the lifter at the camera 0.47-0.58."""

import numpy as np
import pytest

from gymvision.counter import REJECT_CODES
from gymvision.exercises import load_exercises
from gymvision.keypoints import KP
from gymvision.live.counter import LiveConfig, LiveCounter, RepCounted, RepRejected
from gymvision.signals import side_values

from synthetic import rep_profile, sequence_for_signal

EX = load_exercises()
SQUAT = EX["squat"]


def _squats(torso_fraction, conf=0.9):
    """Two squats with the left shoulder put torso_fraction of the image height above the left hip."""
    t, v = rep_profile(2, rest=170.0, far=60.0)
    seq = sequence_for_signal("knee_angle", t, v, side="left", noise_px=1.0)
    s, h = KP["left_shoulder"], KP["left_hip"]
    seq.kps[:, s, 0] = seq.kps[:, h, 0]
    seq.kps[:, s, 1] = seq.kps[:, h, 1] - torso_fraction * seq.height
    seq.kps[:, s, 2] = conf
    return seq


def _run(seq, config=LiveConfig(), frame_size=True):
    counter = LiveCounter(SQUAT, config, (seq.width, seq.height) if frame_size else None)
    events = []
    for ti, kps in zip(seq.t, seq.kps):
        events += counter.update(float(ti), side_values(kps, SQUAT.signal), kps)
    return events


def _counted(events):
    return [e for e in events if isinstance(e, RepCounted)]


def _close(events):
    return [e for e in events if isinstance(e, RepRejected) and e.code == "too_close"]


def test_too_close_is_a_stable_reject_code():
    assert "too_close" in REJECT_CODES
    assert LiveConfig().max_torso_size == 0.35


@pytest.mark.parametrize("size", [0.45, 0.55])
def test_a_rep_by_someone_at_the_camera_is_rejected(size):
    events = _run(_squats(size))
    assert _counted(events) == []
    rejected = _close(events)
    assert len(rejected) == 2 and rejected[0].side == "left"
    assert f"torso {size:.2f} of the image height" in rejected[0].reason


@pytest.mark.parametrize("size", [0.15, 0.25, 0.3])
def test_reps_at_the_lifters_distance_count(size):
    events = _run(_squats(size))
    assert len(_counted(events)) == 2 and _close(events) == []


def test_the_limit_is_configurable():
    assert len(_close(_run(_squats(0.25), LiveConfig(max_torso_size=0.2)))) == 2


def test_a_rep_with_no_confident_torso_is_kept():
    events = _run(_squats(0.55, conf=0.1))
    assert len(_counted(events)) == 2 and _close(events) == []


def test_without_the_frame_size_the_size_is_not_checked():
    assert len(_counted(_run(_squats(0.55), frame_size=False))) == 2


def test_the_torso_size_is_the_median_over_the_rep():
    """Frames of the shoulder guessed far away (a pose glitch) do not reject a rep done at the rack while they are
    under half of it: 38% at 0.7 would bring the mean to 0.39, past the limit, but not the median."""
    seq = _squats(0.2)
    seq.kps[51:69, KP["left_shoulder"], 1] -= 0.5 * seq.height  # 18 of the first rep's 47 frames (37-83)
    assert _close(_run(seq)) == [] and len(_counted(_run(seq))) == 2


def test_it_comes_before_the_bar_drift_rule():
    """A close-up's skeleton is guessed, its "bar" wandering too: rejected as too_close (quiet in core), not bar_drift
    (which core reports as "Not counted")."""
    seq = _squats(0.55)
    drift = np.linspace(0, 0.5 * seq.width, len(seq.t))
    seq.kps[:, KP["left_shoulder"], 0] += drift  # the shoulder, squat's bar, drifts
    assert [e.code for e in _run(seq) if isinstance(e, RepRejected)] == ["too_close", "too_close"]


def test_both_sides_torsos_are_averaged():
    """With both sides confident, the size is their mean length: one side guessed long does not decide it alone."""
    seq = _squats(0.2)
    for j in ("shoulder", "hip"):
        seq.kps[:, KP[f"right_{j}"], :] = seq.kps[:, KP[f"left_{j}"], :]
    seq.kps[:, KP["right_shoulder"], 1] = seq.kps[:, KP["right_hip"], 1] - 0.45 * seq.height
    assert np.isclose((0.2 + 0.45) / 2, 0.325) and _close(_run(seq)) == []
