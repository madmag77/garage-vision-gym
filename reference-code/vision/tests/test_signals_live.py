import numpy as np
import pytest

from gymvision.keypoints import KP, N_KEYPOINTS
from gymvision.signals import SIDES, SideSelector, compute_signal, side_values

from synthetic import rep_profile, sequence_for_signal


@pytest.mark.parametrize("name", ["knee_angle", "hip_angle", "elbow_angle", "wrist_height"])
def test_side_values_per_frame_match_compute_signal(name):
    rest, far = (0.9, 0.1) if name == "wrist_height" else (175.0, 80.0)
    t, v = rep_profile(2, rest=rest, far=far)
    seq = sequence_for_signal(name, t, v, side="right", noise_px=2.0)
    offline = compute_signal(seq, name)  # picks the right side: it is the confident one
    live = np.array([side_values(frame, name)["right"][0] for frame in seq.kps])
    np.testing.assert_allclose(live, offline)


def test_side_values_of_an_empty_frame_are_nan_with_confidence_minus_one():
    values = side_values(np.full((N_KEYPOINTS, 3), np.nan), "knee_angle")
    assert set(values) == set(SIDES)
    assert all(np.isnan(v) and c == -1.0 for v, c in values.values())


def _frame3d(points, conf=0.9):
    kps = np.full((N_KEYPOINTS, 4), np.nan)
    for name, xyz in points.items():
        kps[KP[name]] = (*xyz, conf)
    return kps


def test_3d_angle_signal():
    kps = _frame3d({"right_hip": (0.0, 0.0, 1.0), "right_knee": (0.0, 0.0, 0.5), "right_ankle": (0.0, 0.5, 0.5)})
    value, conf = side_values(kps, "knee_angle")["right"]
    assert value == pytest.approx(90.0)
    assert conf == pytest.approx(0.9)


def test_3d_wrist_height_is_measured_along_z_in_torso_lengths():
    kps = _frame3d({"left_shoulder": (0.0, 0.0, 1.5), "left_hip": (0.0, 0.0, 1.0), "left_wrist": (0.1, 0.2, 2.0)})
    value, _ = side_values(kps, "wrist_height")["left"]
    assert value == pytest.approx(1.0)  # wrist 0.5 m above the shoulder, torso 0.5 m


def _feed(selector, confs, fps=30.0):
    """confs: (left, right) per frame; returns the side chosen on each frame."""
    return [selector.update(i / fps, {"left": left, "right": right}) for i, (left, right) in enumerate(confs)]


def test_selector_starts_with_the_more_confident_valid_side():
    assert _feed(SideSelector(), [(0.5, 0.8)]) == ["right"]
    assert _feed(SideSelector(), [(0.8, 0.8)]) == ["left"]
    assert _feed(SideSelector(), [(0.1, -1.0)]) == [None]


def test_selector_ignores_a_short_spell_of_the_other_side_being_better():
    chosen = _feed(SideSelector(switch_seconds=1.0), [(0.9, 0.5)] * 10 + [(0.5, 0.9)] * 20 + [(0.9, 0.5)] * 10)
    assert set(chosen) == {"left"}


def test_selector_switches_once_the_other_side_was_better_for_switch_seconds():
    chosen = _feed(SideSelector(switch_seconds=1.0), [(0.9, 0.5)] * 10 + [(0.5, 0.9)] * 40)
    first_right = chosen.index("right")
    assert first_right in (40, 41)  # 1.0 s (30 frames) after the right side became better at frame 10
    assert set(chosen[first_right:]) == {"right"}


def test_selector_follows_the_other_side_when_its_own_disappears():
    chosen = _feed(SideSelector(switch_seconds=0.5), [(0.9, 0.5)] * 5 + [(-1.0, 0.4)] * 30)
    assert chosen[-1] == "right"


def test_selector_margin_keeps_a_close_call():
    chosen = _feed(SideSelector(switch_seconds=0.2, margin=0.1), [(0.85, 0.80)] + [(0.80, 0.85)] * 60)
    assert set(chosen) == {"left"}


def test_selector_reset_forgets_the_side():
    selector = SideSelector()
    _feed(selector, [(0.9, 0.5)])
    selector.reset()
    assert selector.side is None
