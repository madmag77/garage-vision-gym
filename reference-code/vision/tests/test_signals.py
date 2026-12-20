import numpy as np
import pytest

from gymvision.keypoints import KP
from gymvision.signals import SIGNALS, compute_signal, torso_tilt

from synthetic import sequence_for_signal

T = np.arange(5) / 30.0


def test_signal_names():
    assert set(SIGNALS) == {"knee_angle", "hip_angle", "elbow_angle", "wrist_height"}


@pytest.mark.parametrize("name", ["knee_angle", "hip_angle", "elbow_angle"])
def test_angle_signals_recover_the_angle(name):
    angles = np.array([170.0, 140.0, 100.0, 60.0, 170.0])
    seq = sequence_for_signal(name, T, angles)
    np.testing.assert_allclose(compute_signal(seq, name), angles, atol=1e-6)


def test_wrist_height_in_torso_lengths():
    heights = np.array([1.2, 0.5, 0.0, -0.8, 1.0])
    seq = sequence_for_signal("wrist_height", T, heights)
    np.testing.assert_allclose(compute_signal(seq, "wrist_height"), heights, atol=1e-6)


RIGHT = [i for name, i in KP.items() if name.startswith("right_")]
KNEE = {side: [KP[f"{side}_{p}"] for p in ("hip", "knee", "ankle")] for side in ("left", "right")}


def _two_sided(t, left_deg, right_deg, left_conf, right_conf):
    """Knee angle on both sides: left/right values and confidences (scalars or per-frame arrays)."""
    n = len(t)
    left = sequence_for_signal("knee_angle", t, np.broadcast_to(left_deg, n), side="left")
    right = sequence_for_signal("knee_angle", t, np.broadcast_to(right_deg, n), side="right")
    left.kps[:, RIGHT] = right.kps[:, RIGHT]
    left.kps[:, KNEE["left"], 2] = np.broadcast_to(left_conf, n)[:, None]
    left.kps[:, KNEE["right"], 2] = np.broadcast_to(right_conf, n)[:, None]
    return left


@pytest.mark.parametrize(
    "left_conf, right_conf, expected", [(0.6, 0.9, 95.0), (0.9, 0.6, 120.0)], ids=["right", "left"]
)
def test_uses_the_more_confident_side(left_conf, right_conf, expected):
    seq = _two_sided(T, 120.0, 95.0, left_conf, right_conf)
    np.testing.assert_allclose(compute_signal(seq, "knee_angle"), expected, atol=1e-6)


def test_side_does_not_flip_when_confidences_alternate():
    t = np.arange(300) / 30.0
    swap = np.where(np.arange(300) % 2 == 0, 0.78, 0.82)
    out = compute_signal(_two_sided(t, 120.0, 95.0, swap, 1.6 - swap), "knee_angle")
    assert len(np.unique(np.round(out, 6))) == 1


def test_side_does_not_flip_with_noisy_confidences():
    t = np.arange(300) / 30.0
    rng = np.random.default_rng(0)
    left_conf, right_conf = rng.uniform(0.78, 0.82, 300), rng.uniform(0.79, 0.83, 300)
    out = compute_signal(_two_sided(t, 120.0, 95.0, left_conf, right_conf), "knee_angle")
    np.testing.assert_allclose(out, 95.0, atol=1e-6)


def test_falls_back_to_the_other_side_where_the_chosen_side_drops_out():
    right_conf = np.array([0.9, 0.1, np.nan, 0.9, 0.9])
    out = compute_signal(_two_sided(T, 120.0, 95.0, 0.6, right_conf), "knee_angle")
    np.testing.assert_allclose(out, [95.0, 120.0, 120.0, 95.0, 95.0], atol=1e-6)


def test_confident_side_with_a_collapsed_limb_is_not_used():
    seq = _two_sided(T, 120.0, 95.0, 0.6, 0.9)
    seq.kps[2, KNEE["right"], :2] = 300.0  # hip, knee and ankle on one point: angle undefined
    out = compute_signal(seq, "knee_angle")
    np.testing.assert_allclose(out, [95.0, 95.0, 120.0, 95.0, 95.0], atol=1e-6)


def test_low_confidence_gives_nan():
    seq = sequence_for_signal("knee_angle", T, np.full(5, 120.0), conf=0.2)
    assert np.isnan(compute_signal(seq, "knee_angle", min_conf=0.3)).all()


def test_missing_person_frame_gives_nan():
    seq = sequence_for_signal("knee_angle", T, np.full(5, 120.0))
    seq.kps[2] = np.nan
    out = compute_signal(seq, "knee_angle")
    assert np.isnan(out[2])
    assert not np.isnan(out[1])


def test_unknown_signal_is_rejected():
    seq = sequence_for_signal("knee_angle", T, np.full(5, 120.0))
    with pytest.raises(ValueError):
        compute_signal(seq, "nose_angle")


def test_a_side_seen_in_few_frames_is_not_chosen_for_its_confidence():
    # 10 s side view: the near (left) side is valid throughout at 0.6; the far (right) side is valid in
    # only ~30% of the frames, but at 0.9 there. Choosing the far side would switch to the near side
    # and back about 130 times.
    t = np.arange(300) / 30.0
    right_conf = np.where(np.random.default_rng(0).random(300) < 0.3, 0.9, 0.1)
    out = compute_signal(_two_sided(t, 120.0, 95.0, 0.6, right_conf), "knee_angle")
    np.testing.assert_allclose(out, 120.0, atol=1e-6)


def _torso(tilt_deg, shoulder_conf=0.9, hip_conf=0.9, side="left"):
    """One frame with the shoulder and hip of `side` placed for a torso `tilt_deg` from vertical (image y down)."""
    kps = np.zeros((1, 26, 3))
    s, h = KP[f"{side}_shoulder"], KP[f"{side}_hip"]
    a = np.radians(tilt_deg)
    kps[0, s] = [500.0 + 300 * np.sin(a), 400.0 - 300 * np.cos(a), shoulder_conf]  # shoulder above and ahead of hip
    kps[0, h] = [500.0, 400.0, hip_conf]
    return torso_tilt(kps, 0.3)


@pytest.mark.parametrize("tilt", [0.0, 5.0, 30.0, 65.0, 90.0])
def test_torso_tilt_is_the_angle_from_vertical(tilt):
    np.testing.assert_allclose(_torso(tilt), [tilt], atol=1e-6)


def test_torso_tilt_is_unsigned_whichever_way_the_lifter_faces():
    np.testing.assert_allclose(_torso(-65.0), [65.0], atol=1e-6)


def test_torso_tilt_uses_the_midpoint_of_the_confident_shoulders_and_hips():
    kps = np.zeros((1, 26, 3))
    for side, dx in (("left", 0.0), ("right", 100.0)):  # both sides vertical, 100 px apart: tilt stays 0
        kps[0, KP[f"{side}_shoulder"]] = [500 + dx, 100, 0.9]
        kps[0, KP[f"{side}_hip"]] = [500 + dx, 400, 0.9]
    np.testing.assert_allclose(torso_tilt(kps, 0.3), [0.0], atol=1e-6)
    kps[0, KP["right_shoulder"], 2] = 0.1  # not confident: left shoulder only
    kps[0, KP["right_shoulder"], 0] = 9999  # ignored, not averaged in
    kps[0, KP["right_hip"], 2] = 0.1
    np.testing.assert_allclose(torso_tilt(kps, 0.3), [0.0], atol=1e-6)


@pytest.mark.parametrize("which", ["shoulder_conf", "hip_conf"])
def test_torso_tilt_is_nan_without_a_confident_shoulder_or_hip(which):
    assert np.isnan(_torso(65.0, **{which: 0.1})).all()


def test_torso_tilt_is_nan_when_nobody_is_there():
    assert np.isnan(torso_tilt(np.full((3, 26, 3), np.nan), 0.3)).all()


def test_torso_tilt_never_uses_a_vector_across_the_two_sides():
    """Only the left shoulder and the right hip are confident: no side has a whole shoulder-hip pair, so no tilt
    (the cross-side vector here would read 45 degrees for a torso that is upright)."""
    kps = np.zeros((1, 26, 3))
    kps[0, KP["left_shoulder"]] = [700, 100, 0.9]
    kps[0, KP["right_hip"]] = [500, 300, 0.9]
    assert np.isnan(torso_tilt(kps, 0.3)).all()


def test_torso_tilt_uses_the_one_side_whose_shoulder_and_hip_are_both_confident():
    """Left has a pair (upright); the right shoulder alone (far off to the side) is not averaged in."""
    kps = np.zeros((1, 26, 3))
    kps[0, KP["left_shoulder"]] = [500, 100, 0.9]
    kps[0, KP["left_hip"]] = [500, 400, 0.9]
    kps[0, KP["right_shoulder"]] = [900, 100, 0.9]
    np.testing.assert_allclose(torso_tilt(kps, 0.3), [0.0], atol=1e-6)
