"""squat counts a rep only when the hands were up at the bar (min_wrist_height): once a lifter crouching to
pick a plate up off the floor while loading the bar was counted a squat, the knees bent to 90 deg with the hands at the
floor. Rejected as "posture", like a row done standing. Real squats (84 reps, side camera,
live-like pose) held the higher wrist +0.04 to +0.43 torso lengths above the shoulders (rep median); the plate pickups
-0.89 and -0.99, a lifter standing right at the camera -0.72."""

import numpy as np
import pytest

from gymvision.exercises import load_exercises
from gymvision.keypoints import KP
from gymvision.live.counter import RepCounted, RepRejected, count_live
from gymvision.pipeline import count_reps, hands_rejection

from synthetic import LIMB_PX, lay_down, rep_profile, sequence_for_signal

EX = load_exercises()
SQUAT = EX["squat"]


def _squats(n=3):
    t, v = rep_profile(n, rest=170.0, far=60.0)
    return sequence_for_signal("knee_angle", t, v, side="left", noise_px=1.0)


def _with_hands(seq, height, conf=0.9, side="left"):
    """Put a shoulder LIMB_PX above the hip (a torso of LIMB_PX) and the wrist `height` torso lengths above it (an
    array: per frame)."""
    hip = seq.kps[:, KP["left_hip"], :2]
    s, w = KP[f"{side}_shoulder"], KP[f"{side}_wrist"]
    seq.kps[:, s, 0], seq.kps[:, s, 1] = hip[:, 0], hip[:, 1] - LIMB_PX
    seq.kps[:, w, 0] = hip[:, 0] + 30.0
    seq.kps[:, w, 1] = seq.kps[:, s, 1] - np.broadcast_to(height, len(seq.t)) * LIMB_PX
    if side != "left":
        seq.kps[:, KP[f"{side}_hip"], :] = seq.kps[:, KP["left_hip"], :]
    seq.kps[:, [s, w], 2] = conf
    return seq


def test_the_squat_has_its_rule():
    assert SQUAT.min_wrist_height == -0.4
    assert {slug for slug, e in EX.items() if e.min_wrist_height is not None} == {"squat"}


def test_hands_at_the_bar_count_and_hands_at_the_floor_are_rejected_live():
    seq = _squats()
    last = seq.t >= seq.t[-1] - 2.6  # the third squat (2 s) and the hold after it
    seq = _with_hands(seq, np.where(last, -0.9, 0.2))
    events = count_live(seq, SQUAT)
    assert [e.count for e in events if isinstance(e, RepCounted)] == [1, 2]
    (rejected,) = [e for e in events if isinstance(e, RepRejected)]
    assert rejected.code == "posture"
    assert "-0.90 torso lengths" in rejected.reason and "needs ≥ -0.4" in rejected.reason


def test_offline_counting_rejects_it_too():
    seq = _squats()
    result = count_reps(_with_hands(seq, np.where(seq.t >= seq.t[-1] - 2.6, -0.9, 0.2)), SQUAT)
    assert len(result.reps) == 2
    assert [r.code for r in result.rejected] == ["posture"]


def test_unseen_hands_keep_the_squat():
    """Hands behind the head are often not seen from the side: a rep with no confident wrist counts."""
    seq = _with_hands(_squats(), -0.9, conf=0.1)
    assert [e.count for e in count_live(seq, SQUAT) if isinstance(e, RepCounted)] == [1, 2, 3]


def test_the_higher_hand_counts():
    """The near hand may be hidden by the head or read low; one hand up at the bar is enough."""
    frames = _with_hands(_with_hands(_squats(1), -0.9, side="right"), 0.2).kps
    assert hands_rejection(frames, SQUAT) is None
    assert hands_rejection(_with_hands(_squats(1), -0.9, side="right").kps, SQUAT) is not None


def test_the_hand_height_is_the_median_over_the_rep():
    """Frames of the wrist guessed at the floor (a pose glitch) do not reject a rep done with the hands up while they
    are under half of it: 40% at -1.8 would bring the mean to -0.6, past the limit, but not the median."""
    rep = _with_hands(_squats(1), 0.2).kps[30:90]  # the rep: 2 s after a 1 s hold
    rep[:24, KP["left_wrist"], 1] += 2 * LIMB_PX
    assert hands_rejection(rep, SQUAT) is None
    rep[:36, KP["left_wrist"], 1] = rep[0, KP["left_wrist"], 1]  # more than half: rejected
    assert hands_rejection(rep, SQUAT) is not None


def test_an_exercise_without_the_rule_is_not_checked():
    assert hands_rejection(_with_hands(_squats(1), -0.9).kps, EX["deadlift"]) is None


@pytest.mark.parametrize("bad", [-3, 3, "high", True, float("nan")])
def test_min_wrist_height_must_be_a_number_of_torso_lengths(tmp_path, bad):
    path = tmp_path / "ex.yaml"
    path.write_text(
        "exercises:\n  squat:\n    name: Squat\n    category: barbell\n    signal: knee_angle\n    views: 3d\n"
        f"    min_wrist_height: {'.nan' if bad != bad else bad}\n"
        "    counter: {rest_threshold: 155, far_threshold: 120, full_rom_threshold: 95}\n"
    )
    with pytest.raises(ValueError, match="min_wrist_height"):
        load_exercises(path)


def _bench_sitting_up(tilt_last):
    """Three bench presses lying down (the torso 90 deg from vertical); in the last one, and the hold after it, the
    torso at tilt_last (sitting up after racking the bar, the arms coming up with the body)."""
    t, v = rep_profile(3, rest=0.95, far=0.2)
    seq = lay_down(sequence_for_signal("wrist_height", t, v, side="left", noise_px=1.0), ("left",))
    last = seq.t >= seq.t[-1] - 2.6
    s, h = KP["left_shoulder"], KP["left_hip"]
    a = np.radians(tilt_last)
    seq.kps[last, h, 0] = seq.kps[last, s, 0] + LIMB_PX * np.sin(a)
    seq.kps[last, h, 1] = seq.kps[last, s, 1] + LIMB_PX * np.cos(a)
    return seq


def test_sitting_up_after_the_bench_is_not_a_press():
    """Once, sitting up after racking the bar read 73 deg from vertical (presses 91-95): bench_press's
    min_torso_tilt (80) rejects it as posture, live and offline."""
    bench = EX["bench_press"]
    seq = _bench_sitting_up(73)
    events = count_live(seq, bench)
    assert [e.count for e in events if isinstance(e, RepCounted)] == [1, 2]
    assert [e.code for e in events if isinstance(e, RepRejected)] == ["posture"]
    result = count_reps(seq, bench)
    assert len(result.reps) == 2 and [r.code for r in result.rejected] == ["posture"]
    assert [e.count for e in count_live(_bench_sitting_up(88), bench) if isinstance(e, RepCounted)] == [1, 2, 3]
