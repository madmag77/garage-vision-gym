from pathlib import Path

import numpy as np
import pytest

from gymvision.exercises import load_exercises
from gymvision.keypoints import KP, KeypointSequence
from gymvision.live.counter import LiveConfig, LiveCounter, RepCounted, RepRejected, count_live, vertex_joint
from gymvision.pipeline import count_reps
from gymvision.signals import side_values

from synthetic import fast_rep_seconds, lay_down, rep_profile, sequence_for_signal

EX = load_exercises()
GOLDEN = Path(__file__).resolve().parents[1] / "golden" / "fixtures"


def _reps(events):
    return [e for e in events if isinstance(e, RepCounted)]


def _rest_and_far(ex):
    """Signal values comfortably past the rest threshold and past full range of motion (as in test_pipeline)."""
    c = ex.counter
    gap = abs(c.rest_threshold - c.far_threshold)
    sign = 1.0 if c.rest_side == "high" else -1.0
    rest = c.rest_threshold + sign * 0.5 * gap
    far = c.full_rom_threshold - sign * 0.5 * gap
    if ex.signal.endswith("_angle"):
        rest, far = (float(np.clip(x, 5.0, 178.0)) for x in (rest, far))
    return rest, far


def test_one_event_per_rep_with_a_running_count():
    t, v = rep_profile(5, rest=175, far=80)
    reps = _reps(count_live(sequence_for_signal("knee_angle", t, v, noise_px=1.0), EX["squat"]))
    assert [e.count for e in reps] == [1, 2, 3, 4, 5]
    assert all(e.set_index == 1 and not e.rep.partial for e in reps)
    assert {e.side for e in reps} == {"left"} and {e.source for e in reps} == {"2d"}
    assert all(e.t == e.rep.t_end for e in reps)


@pytest.mark.parametrize("slug", sorted(EX))
def test_live_matches_offline_on_synthetic_sets(slug):
    ex = EX[slug]
    rest, far = _rest_and_far(ex)
    t, v = rep_profile(5, rest=rest, far=far, rep_seconds=fast_rep_seconds(slug, 1.2))
    seq = sequence_for_signal(ex.signal, t, v, noise_px=3.0)
    if ex.min_torso_tilt is not None and ex.signal == "wrist_height":
        seq = lay_down(seq, ("left",))  # the bench is pressed lying down
    offline = [r.t_end for r in count_reps(seq, ex).reps if not r.partial]
    live = [e.rep.t_end for e in _reps(count_live(seq, ex)) if not e.rep.partial]
    assert live == offline
    assert len(live) == 5


def test_partial_reps_are_reported_but_not_counted():
    t, v = rep_profile(3, rest=175, far=108)  # above parallel: past far_threshold 120, short of full_rom 95
    reps = _reps(count_live(sequence_for_signal("knee_angle", t, v, noise_px=1.0), EX["squat"]))
    assert [(e.count, e.partial_count, e.rep.partial) for e in reps] == [(0, 1, True), (0, 2, True), (0, 3, True)]


def test_a_rep_whose_bar_drifts_is_rejected_when_it_completes():
    t, v = rep_profile(5, rest=175, far=80)  # 30 fps: hold 30 frames, then (rep 60 + hold 30) per rep
    seq = sequence_for_signal("knee_angle", t, v, noise_px=1.0)  # left hip at (500, 600)
    seq.kps[:, KP["left_shoulder"]] = (500.0, 400.0, 0.9)  # the bar on the back
    seq.kps[120:180, KP["left_shoulder"], 0] += np.linspace(0.0, 150.0, 60)  # slides during rep 2
    events = count_live(seq, EX["squat"])
    assert [e.count for e in _reps(events)] == [1, 2, 3, 4]
    rejected = [e for e in events if isinstance(e, RepRejected)]
    assert len(rejected) == 1
    assert "drifted" in rejected[0].reason and rejected[0].code == "bar_drift"
    assert rejected[0].side == "left"


def test_a_too_fast_cycle_is_rejected_with_its_reason():
    t, v = rep_profile(1, rest=175, far=80, rep_seconds=0.4)
    events = count_live(sequence_for_signal("knee_angle", t, v), EX["squat"])
    assert _reps(events) == []
    assert len(events) == 1 and isinstance(events[0], RepRejected) and events[0].code == "too_short"


def test_a_frame_with_nobody_counts_as_no_data():
    counter = LiveCounter(EX["squat"])
    empty = side_values(np.full((26, 3), np.nan), "knee_angle")
    assert counter.update(0.0, empty, None) == []
    assert (counter.count, counter.partial_count, counter.set_index) == (0, 0, 1)


def test_sources_say_where_the_completing_value_came_from():
    t, v = rep_profile(1, rest=175, far=80)
    seq = sequence_for_signal("knee_angle", t, v)
    counter = LiveCounter(EX["squat"])
    events = []
    for ti, kps in zip(seq.t, seq.kps):
        events += counter.update(float(ti), side_values(kps, "knee_angle"), kps, {"left": "3d", "right": "2d"})
    assert [e.source for e in _reps(events)] == ["3d"]


def test_a_rep_whose_signal_joints_leave_the_image_is_rejected():
    """The pose model still places joints the camera no longer sees, outside the image (the lifter walking out of
    the frame after a set: golden dumbbell_row-01). A rep built from them was not seen, so it is not counted."""
    t, v = rep_profile(2, rest=175, far=80)  # rep 2 spans frames 120-180
    seq = sequence_for_signal("knee_angle", t, v, noise_px=1.0)
    leg = [KP["left_hip"], KP["left_knee"], KP["left_ankle"]]
    seq.kps[135:165, leg, 0] -= 600.0  # the whole leg moves: the knee angle is unchanged, the knee is at x < 0
    events = count_live(seq, EX["squat"])
    assert [e.count for e in _reps(events)] == [1]
    rejected = [e for e in events if isinstance(e, RepRejected)]
    assert len(rejected) == 1 and "outside the image" in rejected[0].reason and rejected[0].side == "left"
    assert rejected[0].code == "outside_image"


def test_the_image_check_needs_the_frame_size():
    t, v = rep_profile(1, rest=175, far=80)
    seq = sequence_for_signal("knee_angle", t, v)
    seq.kps[45:75, KP["left_knee"], 0] -= 600.0  # the knee alone moves out: the angle changes, but still a rep
    counter = LiveCounter(EX["squat"])  # no frame_size: not checked
    events = []
    for ti, kps in zip(seq.t, seq.kps):
        events += counter.update(float(ti), side_values(kps, "knee_angle"), kps)
    assert len(_reps(events)) == 1


def _count_2d(seq, ex, sources=None, config=None):
    counter = LiveCounter(ex, config or LiveConfig(), (seq.width, seq.height))
    events = []
    for ti, kps in zip(seq.t, seq.kps):
        events += counter.update(float(ti), side_values(kps, ex.signal), kps, sources)
    return events


def _outside(events):
    return [e for e in events if isinstance(e, RepRejected) and "outside the image" in e.reason]


def test_a_static_end_joint_outside_the_image_does_not_reject_reps():
    """Only the moving vertex joint is checked: a tightly framed lifter whose hip (here) or ankle is just past the
    edge is still seen doing the rep."""
    t, v = rep_profile(5, rest=175, far=80)
    seq = sequence_for_signal("knee_angle", t, v, noise_px=1.0)  # hip at y 600, knee at 800, ankle below
    seq.kps[:, :, 1] -= 610.0  # the hip 10 px above the top edge in every frame; knee and ankle inside
    assert (seq.kps[:, KP["left_hip"], 1] < 0).all()
    events = _count_2d(seq, EX["squat"])
    assert len(_reps(events)) == 5 and _outside(events) == []


@pytest.mark.skip(reason="plays back a recording that is not published")
def test_squat_with_the_ankles_just_below_the_frame_counts_every_rep():
    """Reviewer's probe: squat-01 with the image cut just above the median ankle (a phone framed tightly at the feet)
    rejected all 7 reps when every signal joint was checked."""
    seq = KeypointSequence.load(GOLDEN / "squat-01.json.gz")
    ankle = seq.kps[:, KP["left_ankle"], 1]
    cut = KeypointSequence(t=seq.t, kps=seq.kps, width=seq.width, height=int(np.nanpercentile(ankle, 50)) - 5)
    events = count_live(cut, EX["squat"])
    assert len([e for e in _reps(events) if not e.rep.partial]) == 7 and _outside(events) == []


LEG = [KP["left_hip"], KP["left_knee"], KP["left_ankle"]]


def _knee_out(seq, frames):
    """Move the whole leg so the knee is 5 px left of the image in these frames: the knee angle is unchanged."""
    seq.kps[frames[:, None], LEG, 0] -= seq.kps[frames, KP["left_knee"], 0][:, None] + 5.0


def _rep_frames(seq, ex):
    """Frame indices of each counted rep (t_start..t_end) with no image check."""
    reps = _reps(count_live(KeypointSequence(t=seq.t, kps=seq.kps, width=0, height=0), ex))
    return [np.flatnonzero((seq.t >= e.rep.t_start) & (seq.t <= e.rep.t_end)) for e in reps]


def test_a_brief_clip_of_the_vertex_joint_still_counts():
    t, v = rep_profile(2, rest=175, far=80)
    seq = sequence_for_signal("knee_angle", t, v, noise_px=1.0)
    frames = _rep_frames(seq, EX["squat"])[1]
    clip = frames[: max(1, int(0.05 * len(frames)))]  # <= 5% of the rep's frames
    _knee_out(seq, clip)
    events = _count_2d(seq, EX["squat"])
    assert len(_reps(events)) == 2 and _outside(events) == []


@pytest.mark.parametrize("source, counted", [("2d", 1), ("3d", 2)])
def test_the_vertex_joint_outside_for_over_a_quarter_of_a_rep_rejects_a_2d_rep(source, counted):
    t, v = rep_profile(2, rest=175, far=80)
    seq = sequence_for_signal("knee_angle", t, v, noise_px=1.0)
    frames = _rep_frames(seq, EX["squat"])[1]
    out = frames[: int(0.3 * len(frames)) + 1]  # > 25% of the rep's frames
    _knee_out(seq, out)
    events = _count_2d(seq, EX["squat"], {"left": source, "right": source})
    assert len(_reps(events)) == counted
    assert len(_outside(events)) == 2 - counted  # a 3D value is not limited to the side camera's image


def test_the_outside_image_fraction_is_configurable():
    t, v = rep_profile(2, rest=175, far=80)
    seq = sequence_for_signal("knee_angle", t, v, noise_px=1.0)
    frames = _rep_frames(seq, EX["squat"])[1]
    _knee_out(seq, frames[: len(frames) // 2])  # half the rep
    assert len(_reps(_count_2d(seq, EX["squat"]))) == 1
    assert len(_reps(_count_2d(seq, EX["squat"], config=LiveConfig(outside_image_fraction=0.6)))) == 2


def test_the_checked_joint_is_the_signals_vertex():
    assert {s: vertex_joint(s) for s in ("knee_angle", "hip_angle", "elbow_angle", "wrist_height")} == {
        "knee_angle": "knee", "hip_angle": "hip", "elbow_angle": "elbow", "wrist_height": "wrist"
    }  # fmt: skip
