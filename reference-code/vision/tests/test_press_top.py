"""overhead_press counts a press only when an arm was straightened as the wrists reached the top (min_top_elbow_angle):
once a lifter who racked the bar and walked up to the side camera was counted a press, from keypoints with
the elbow folded shut (3 deg) and the "wrist" above the shoulder. Rejected as "posture", like a row done standing."""

import numpy as np
import pytest

from gymvision.counter import REJECT_CODES
from gymvision.exercises import load_exercises
from gymvision.keypoints import KP
from gymvision.live.counter import RepCounted, RepRejected, count_live
from gymvision.pipeline import TOP_SECONDS, arm_rejection, count_reps
from gymvision.signals import side_signal

from synthetic import rep_profile, sequence_for_signal

EX = load_exercises()
PRESS = EX["overhead_press"]


def _presses(n=3):
    """A press from the rack, then n more (wrist height 0.1 -> 0.95 torso lengths), the left arm in view."""
    t, v = rep_profile(n, rest=0.95, far=0.1, hold_seconds=1.0, start_at_far=True)
    return sequence_for_signal("wrist_height", t, v, side="left", noise_px=1.0)


def _with_elbow(seq, folded, conf=0.9):
    """Put the left elbow in: on the shoulder-wrist line, bent 15 deg out of it (a straight arm reads about 165);
    where `folded`, past the wrist on that line (the elbow folded shut: 0 deg)."""
    s, e, w = (KP[f"left_{j}"] for j in ("shoulder", "elbow", "wrist"))
    shoulder, wrist = seq.kps[:, s, :2], seq.kps[:, w, :2]
    d = wrist - shoulder
    normal = np.stack([-d[:, 1], d[:, 0]], axis=1)
    straight = shoulder + d / 2 + normal * np.tan(np.radians(7.5)) / 2
    seq.kps[:, e, :2] = np.where(np.asarray(folded)[:, None], wrist + d / 2, straight)
    seq.kps[:, e, 2] = conf
    return seq


def test_the_press_has_its_rule():
    assert PRESS.min_top_elbow_angle == 90
    assert {slug for slug, e in EX.items() if e.min_top_elbow_angle is not None} == {"overhead_press"}
    assert "posture" in REJECT_CODES


def test_straight_arms_count_and_a_folded_one_is_rejected_live():
    seq = _presses(2)
    last = seq.t >= seq.t[-1] - 2.6  # the third press (2 s) and the hold after it
    seq = _with_elbow(seq, folded=last)
    assert np.nanmax(side_signal(seq.kps, "elbow_angle", "left")[~last]) > 160
    events = count_live(seq, PRESS)
    assert [e.count for e in events if isinstance(e, RepCounted)] == [1, 2]
    (rejected,) = [e for e in events if isinstance(e, RepRejected)]
    assert rejected.code == "posture"
    assert "elbows at 0°" in rejected.reason and "needs ≥ 90°" in rejected.reason


def test_offline_counting_rejects_it_too():
    seq = _presses(2)
    result = count_reps(_with_elbow(seq, folded=seq.t >= seq.t[-1] - 2.6), PRESS)
    assert len(result.reps) == 2
    assert [r.code for r in result.rejected] == ["posture"]


def test_an_unseen_elbow_keeps_the_press():
    seq = _presses(2)
    seq = _with_elbow(seq, folded=np.ones(len(seq.t), bool), conf=0.1)  # folded, but under min_conf: not seen
    assert [e.count for e in count_live(seq, PRESS) if isinstance(e, RepCounted)] == [1, 2, 3]


def test_either_arm_straight_is_enough():
    seq = _presses(1)
    straight = _with_elbow(seq, folded=np.zeros(len(seq.t), bool)).kps[-8:].copy()
    folded = _with_elbow(seq, folded=np.ones(len(seq.t), bool)).kps[-8:].copy()
    left = [KP[f"left_{j}"] for j in ("shoulder", "elbow", "wrist")]
    right = [KP[f"right_{j}"] for j in ("shoulder", "elbow", "wrist")]
    assert arm_rejection(straight, PRESS) is None
    assert arm_rejection(folded, PRESS) is not None
    folded[:, right] = straight[:, left]  # the other arm, straight
    assert arm_rejection(folded, PRESS) is None


def test_the_window_is_the_last_moment_before_the_top():
    assert TOP_SECONDS == pytest.approx(0.25)


@pytest.mark.parametrize("bad", [0, -5, 180, 200, "straight", True])
def test_min_top_elbow_angle_must_be_an_angle(tmp_path, bad):
    path = tmp_path / "ex.yaml"
    path.write_text(
        "exercises:\n  press:\n    name: Press\n    category: barbell\n    signal: wrist_height\n    views: side_only\n"
        f"    min_top_elbow_angle: {bad}\n"
        "    counter: {rest_threshold: 0.75, far_threshold: 0.4, full_rom_threshold: 0.25}\n"
    )
    with pytest.raises(ValueError, match="min_top_elbow_angle"):
        load_exercises(path)
