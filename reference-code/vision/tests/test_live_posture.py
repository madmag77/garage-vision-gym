"""dumbbell_row counts a rep only when the torso was tilted at least min_torso_tilt from vertical: arm movements
while standing (picking up, putting down, switching dumbbells) are rejected as "posture"."""

from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest

from gymvision.checks import CheckDef, Measure
from gymvision.counter import REJECT_CODES, Rep
from gymvision.exercises import load_exercises
from gymvision.keypoints import KP, KeypointSequence
from gymvision.live.counter import LiveCounter, RepCounted, RepRejected, SetIdle, count_live
from gymvision.pipeline import count_reps, posture_rejection
from gymvision.signals import median_torso_tilt, side_values

from synthetic import sequence_for_signal

EX = load_exercises()
ROW = EX["dumbbell_row"]
FPS = 30.0
ARM = ("shoulder", "elbow", "wrist")
STANDING, BENT = 5.0, 65.0
TORSO_PX = 300.0


def _cycle(n, rest=165.0, far=75.0):
    u = np.arange(n) / n
    return rest - (rest - far) * (1 - np.cos(2 * np.pi * u)) / 2


def _rest(seconds, rest=165.0):
    return np.full(int(seconds * FPS), rest)


def _reps(n, rest=165.0):
    """n elbow cycles of 1.6 s with 0.4 s holds."""
    return np.concatenate([np.concatenate([_cycle(48, rest), _rest(0.4, rest)]) for _ in range(n)])


def _with_torso(seq, tilt, hip_conf=0.9):
    """Put both hips where a torso `tilt` degrees from vertical (per frame or one value) puts them below the shoulders
    (the arm signals use only shoulder, elbow, wrist, so they are unchanged)."""
    tilt = np.radians(np.broadcast_to(np.asarray(tilt, dtype=float), len(seq.t)))
    both = seq.kps[:, [KP["left_shoulder"], KP["right_shoulder"]]]
    shoulder = both[np.arange(len(seq.t)), both[:, :, 2].argmax(axis=1), :2]  # the confident (arm side) shoulder
    hip = shoulder - TORSO_PX * np.stack([np.sin(tilt), -np.cos(tilt)], axis=1)
    for side in ("left", "right"):
        seq.kps[:, KP[f"{side}_hip"], :2] = hip
        seq.kps[:, KP[f"{side}_hip"], 2] = hip_conf
    return seq


def _two_arms(left, right, tilt, shoulder_conf=0.9):
    t = np.arange(len(left)) / FPS
    seq = sequence_for_signal("elbow_angle", t, right, side="right", conf=shoulder_conf, noise_px=1.0)
    other = sequence_for_signal("elbow_angle", t, left, side="left", conf=shoulder_conf, noise_px=1.0, seed=1)
    arm = [KP[f"left_{j}"] for j in ARM]
    seq.kps[:, arm] = other.kps[:, arm]
    return _with_torso(seq, tilt)


def _left_row(tilt, n=3, hip_conf=0.9, ex=ROW):
    left = np.concatenate([_rest(1.0), _reps(n), _rest(10.0)])
    seq = sequence_for_signal("elbow_angle", np.arange(len(left)) / FPS, left, side="left", noise_px=1.0)
    return seq, count_live(_with_torso(seq, tilt, hip_conf), ex)


def _of(events, kind):
    return [e for e in events if isinstance(e, kind)]


def test_standing_arm_movement_is_rejected_as_posture_and_opens_no_set():
    _, events = _left_row(STANDING)
    rejected = _of(events, RepRejected)
    assert [e.code for e in rejected] == ["posture"] * 3
    assert all(e.set_index == 1 and e.side == "left" for e in rejected)
    assert rejected[0].reason == "torso 5° from vertical (needs ≥ 30°): not a dumbbell row"
    assert _of(events, RepCounted) == [] and _of(events, SetIdle) == []  # no set was opened, so none ended


def test_bent_over_rows_are_counted():
    _, events = _left_row(BENT)
    assert [e.count for e in _of(events, RepCounted)] == [1, 2, 3]
    assert _of(events, RepRejected) == []


def test_a_rep_counts_at_exactly_the_minimum_tilt_and_not_below_it():
    """The rule is: median tilt >= min_torso_tilt counts."""
    seq, _ = _left_row(30.0)
    median = median_torso_tilt(seq.kps)
    assert median == pytest.approx(30.0)
    assert posture_rejection(seq.kps, replace(ROW, min_torso_tilt=median)) is None
    assert posture_rejection(seq.kps, replace(ROW, min_torso_tilt=np.nextafter(median, 90.0))) is not None


@pytest.mark.parametrize("tilt, counted", [(29.0, False), (31.0, True)])
def test_a_degree_either_side_of_30(tilt, counted):
    _, events = _left_row(tilt)
    assert bool(_of(events, RepCounted)) is counted


def test_a_rep_whose_torso_is_not_visible_is_kept():
    _, events = _left_row(STANDING, hip_conf=0.1)  # hips not confident: no torso on any frame
    assert [e.count for e in _of(events, RepCounted)] == [1, 2, 3]
    assert _of(events, RepRejected) == []


def test_the_median_over_the_rep_decides_not_a_single_frame():
    left = np.concatenate([_rest(1.0), _reps(1), _rest(10.0)])
    tilt = np.full(len(left), BENT)
    tilt[40:44] = 0.0  # four stray upright frames inside the rep
    seq = sequence_for_signal("elbow_angle", np.arange(len(left)) / FPS, left, side="left", noise_px=1.0)
    assert len(_of(count_live(_with_torso(seq, tilt), ROW), RepCounted)) == 1


def test_an_exercise_without_min_torso_tilt_ignores_posture():
    assert EX["curl"].min_torso_tilt is None
    seq, events = _left_row(STANDING, ex=replace(ROW, min_torso_tilt=None))
    assert [e.count for e in _of(events, RepCounted)] == [1, 2, 3]


def test_standing_cycles_while_switching_arms_do_not_split_the_set():
    """Left rows bent over, then two standing right-arm cycles (picking up the other dumbbell), then right rows bent
    over 12 s later. The standing cycles are rejected, so the 30 s switching window (no right rep yet) still applies and
    the set stays one set."""
    # (left arm, right arm, bent over?) per stretch; the arm not listed holds at rest
    stretches = [
        (None, None, False, _rest(1.0)),
        ("left", None, True, _reps(3)),
        (None, None, False, _rest(4.0)),
        ("right", None, False, _reps(2)),  # standing, switching dumbbells
        (None, None, False, _rest(12.0)),
        ("right", None, True, _reps(3)),
        (None, None, False, _rest(10.0)),
    ]
    left, right, tilt = [], [], []
    for arm, _, bent, values in stretches:
        rest = np.full(len(values), 165.0)
        left.append(values if arm == "left" else rest)
        right.append(values if arm == "right" else rest)
        tilt.append(np.full(len(values), BENT if bent else STANDING))
    events = count_live(_two_arms(np.concatenate(left), np.concatenate(right), np.concatenate(tilt)), ROW)
    rejected = _of(events, RepRejected)
    assert [(e.code, e.side) for e in rejected] == [("posture", "right")] * 2
    counted = _of(events, RepCounted)
    assert [(e.set_index, e.side) for e in counted] == [(1, "left")] * 3 + [(1, "right")] * 3
    assert counted[-1].count_by_side == {"left": 3, "right": 3}
    idle = _of(events, SetIdle)  # the one SetIdle ends the set after the last row, not between the arms
    assert [(e.set_index, e.count_by_side) for e in idle] == [(1, {"left": 3, "right": 3})]
    assert idle[0].t > counted[-1].t


def test_count_reps_rejects_standing_reps_with_the_same_code():
    seq, _ = _left_row(STANDING)
    result = count_reps(seq, ROW)
    assert result.count == 0 and [r.code for r in result.rejected] == ["posture"] * 3


def test_count_reps_keeps_bent_over_reps_and_unseen_torsos():
    for tilt, hip_conf in ((BENT, 0.9), (STANDING, 0.1)):
        seq, _ = _left_row(tilt, hip_conf=hip_conf)
        assert count_reps(seq, ROW).count == 3


def test_live_and_offline_counts_agree_on_posture():
    for tilt in (STANDING, BENT):
        seq, events = _left_row(tilt)
        live = [e.rep.t_end for e in _of(events, RepCounted)]
        assert live == [r.t_end for r in count_reps(seq, ROW).reps]


def test_posture_is_a_reject_code():
    assert "posture" in REJECT_CODES


def test_a_posture_rejection_leaves_no_trace_in_the_arm_lane():
    seq = _left_row(STANDING)[0]
    counter = LiveCounter(ROW)
    events = []
    for t, kps in zip(seq.t, seq.kps):
        events += counter.update(float(t), side_values(kps, ROW.signal), kps)
    assert [e.code for e in _of(events, RepRejected)] == ["posture"] * 3
    assert not counter._lanes["left"].counted and not counter._dirty and counter.ignored_mirror == 0


BAR_DRIFT = replace(ROW, max_bar_drift=0.001)  # the synthetic wrist swings sideways: far past this


def test_posture_is_checked_before_bar_drift_live_and_offline():
    seq, events = _left_row(STANDING, ex=BAR_DRIFT)
    assert [e.code for e in _of(events, RepRejected)] == ["posture"] * 3
    assert [r.code for r in count_reps(seq, BAR_DRIFT).rejected] == ["posture"] * 3
    bent, events = _left_row(BENT, ex=BAR_DRIFT)  # bent over, the drift rule still applies
    assert [e.code for e in _of(events, RepRejected)] == ["bar_drift"] * 3
    assert [r.code for r in count_reps(bent, BAR_DRIFT).rejected] == ["bar_drift"] * 3


@pytest.mark.skip(reason="plays back a recording that is not published")
def test_the_golden_walk_off_row_is_rejected_as_posture_before_the_outside_image_rule():
    """dumbbell_row-01: the phantom rep as the lifter walks off (elbow outside the image) is upright (2 deg)."""
    fixture = Path(__file__).resolve().parents[1] / "golden" / "fixtures" / "dumbbell_row-01.json.gz"
    events = count_live(KeypointSequence.load(fixture), ROW)
    assert [e.code for e in _of(events, RepRejected)] == ["started_far", "posture"]
    assert "torso 2° from vertical" in _of(events, RepRejected)[1].reason


# The live measuring of a check (its moments, the frame buffer) on the torso's change from the start to the far point,
# as the row's torso_rise measured it before its twist check replaced it.
ROW_RISE = replace(ROW, checks=(CheckDef("torso_rise", Measure("change", ("torso_tilt",), ("start", "far")), 0),))


def _rising_torso(n, rise):
    """Per-frame tilt for _left_row(tilt, n): bent over (BENT) throughout, except `rise` degrees more upright over
    frames 14-32 of each 48-frame pull (around its far point, frame 24). The window around each rep's start (its last
    frame at rest, about frame 8) stays at BENT."""
    one = np.full(48 + 12, BENT)  # a 1.6 s pull and a 0.4 s hold (_reps)
    one[14:33] = BENT - rise
    return np.concatenate([np.full(30, BENT), np.tile(one, n), np.full(300, BENT)])  # _left_row's 1 s and 10 s rests


def test_each_counted_rep_carries_the_torso_rise_from_its_start_to_its_far_point():
    _, events = _left_row(_rising_torso(3, 10.0), ex=ROW_RISE)
    reps = _of(events, RepCounted)
    assert [e.count for e in reps] == [1, 2, 3]
    assert [e.metrics["torso_rise"] for e in reps] == pytest.approx([10.0] * 3, abs=0.1)


def test_a_torso_that_tips_further_over_rises_by_a_negative_amount():
    _, events = _left_row(_rising_torso(3, -8.0), ex=ROW_RISE)
    assert [e.metrics["torso_rise"] for e in _of(events, RepCounted)] == pytest.approx([-8.0] * 3, abs=0.1)


def test_no_torso_in_view_gives_no_torso_rise():
    _, events = _left_row(BENT, hip_conf=0.1, ex=ROW_RISE)  # hips not confident: no torso on any frame
    assert [e.metrics["torso_rise"] for e in _of(events, RepCounted)] == [None] * 3


def test_a_torso_seen_at_the_start_but_not_at_the_far_point_gives_no_torso_rise():
    seq, _ = _left_row(_rising_torso(3, 10.0), ex=ROW_RISE)
    for k in range(3):  # hips unconfident only around each rep's far point (frame 24 of its 60)
        a = 30 + 60 * k + 14
        seq.kps[a : a + 19, [KP["left_hip"], KP["right_hip"]], 2] = 0.1
    reps = _of(count_live(seq, ROW_RISE), RepCounted)
    assert [e.count for e in reps] == [1, 2, 3]
    assert [e.metrics["torso_rise"] for e in reps] == [None] * 3


def _metrics_of(rep, frame_times, tilt=BENT):
    """LiveCounter._measure's torso_rise for `rep` with a buffer holding side-camera frames at `frame_times`."""
    t = np.asarray(frame_times, dtype=float)
    seq = sequence_for_signal("elbow_angle", t, np.full(len(t), 165.0), side="left", noise_px=0.0)
    counter = LiveCounter(ROW_RISE)
    for ti, kps in zip(seq.t, _with_torso(seq, tilt).kps):
        counter._buffer.append((float(ti), kps))
    return counter._measure(rep, "left")["torso_rise"]


def _rep(t_start, t_far, t_end):
    return Rep(index=1, t_start=t_start, t_far=t_far, t_end=t_end, extreme=75.0, partial=False)


def test_a_moment_the_buffer_no_longer_holds_gives_no_torso_rise():
    times = 10.0 + np.arange(60) / FPS  # frames from 10.0 s to about 12 s
    assert _metrics_of(_rep(10.5, 11.0, 11.5), times) == 0.0
    # the rep began 30+ s before the oldest buffered frame (a long hold at the far point)
    assert _metrics_of(_rep(-25.0, 11.0, 11.5), times) is None
    assert _metrics_of(_rep(10.5, 11.0, 11.5), times[:20]) is None  # far point past the newest frame


def test_a_rep_counted_from_the_far_end_has_no_torso_rise():
    times = 10.0 + np.arange(60) / FPS
    assert _metrics_of(_rep(11.0, 11.0, 11.5), times) is None  # its start was never seen
