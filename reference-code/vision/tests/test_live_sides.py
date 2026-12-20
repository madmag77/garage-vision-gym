import dataclasses
import math

import numpy as np
import pytest

from gymvision.exercises import load_exercises
from gymvision.keypoints import KP
from gymvision.live.counter import LiveCounter, RepCounted, RepRejected, SetIdle, _Lane, count_live
from gymvision.signals import side_values

from synthetic import alternating_profile, lay_down, one_arm_row_both_sides, rep_profile, sequence_for_signal

EX = load_exercises()
ARM = ("shoulder", "elbow", "wrist")


def test_one_arm_exercises_count_each_side():
    assert EX["dumbbell_row"].sides == "each"
    assert EX["curl"].sides == "each"  # alternating curls (Decision 19)
    assert EX["squat"].sides == "either"
    assert EX["bench_press"].sides == EX["chest_fly"].sides == "both"  # lying: the far arm is hidden


def test_unknown_sides_value_is_rejected(tmp_path):
    path = tmp_path / "ex.yaml"
    path.write_text(
        "exercises:\n  x:\n    {name: X, category: dumbbell, signal: elbow_angle, views: 3d, sides: all,\n"
        "     counter: {rest_threshold: 145, far_threshold: 110, full_rom_threshold: 90}}\n"
    )
    with pytest.raises(ValueError, match="sides"):
        load_exercises(path)


def _summary(events):
    return [
        (e.set_index, e.side, e.count_by_side[e.side]) if isinstance(e, RepCounted) else ("idle", e.count_by_side)
        for e in events
        if isinstance(e, RepCounted | SetIdle)
    ]


def test_a_one_arm_row_on_both_sides_is_one_set_counted_per_arm():
    events = count_live(one_arm_row_both_sides(), EX["dumbbell_row"])
    assert _summary(events) == (
        [(1, "left", n) for n in range(1, 6)] + [(1, "right", n) for n in range(1, 6)]
        + [("idle", {"left": 5, "right": 5})]
    )  # fmt: skip
    assert [e.count for e in events if isinstance(e, RepCounted)] == list(range(1, 11))


def test_a_long_walk_round_still_ends_the_set():
    events = count_live(one_arm_row_both_sides(walk_seconds=35.0), EX["dumbbell_row"])
    idle = [e for e in events if isinstance(e, SetIdle)]
    assert idle[0].count_by_side == {"left": 5, "right": 0} and idle[0].reason == "no_rep"


def test_a_mirrored_far_arm_does_not_double_count():
    """The pose model puts the hidden far arm where the working arm is: both sides show the same rows, the far one
    less confidently. Only the working (more confident) side counts."""
    t, v = rep_profile(5, rest=165, far=75)
    seq = sequence_for_signal("elbow_angle", t, v, side="left", noise_px=1.0)
    for j in ARM:
        seq.kps[:, KP[f"right_{j}"], :2] = seq.kps[:, KP[f"left_{j}"], :2]
        seq.kps[:, KP[f"right_{j}"], 2] = 0.5
    counter = LiveCounter(EX["dumbbell_row"])
    reps = []
    for ti, kps in zip(seq.t, seq.kps):
        out = counter.update(float(ti), side_values(kps, "elbow_angle"), kps)
        reps += [e for e in out if isinstance(e, RepCounted)]
    assert [(e.side, e.count) for e in reps] == [("left", n) for n in range(1, 6)]


def _curls(left, right):
    """One 2D sequence with both arms' elbow angles: the right (near) arm from one synthetic limb, the left from
    another."""
    t = np.arange(len(left)) / 30.0
    seq = sequence_for_signal("elbow_angle", t, right, side="right", noise_px=1.0)
    other = sequence_for_signal("elbow_angle", t, left, side="left", noise_px=1.0, seed=1)
    arm = [KP[f"left_{j}"] for j in ARM]
    seq.kps[:, arm] = other.kps[:, arm]
    return seq


def test_alternating_curls_count_both_arms_in_one_set():
    """Curls are alternating (Decision 19): left, right, left, ... in one set. Each arm's lane counts its own reps,
    concurrently; neither is taken for the other's mirror."""
    _, left, right = alternating_profile(4, rest=170, far=40, tail_seconds=9.0)
    events = count_live(_curls(left, right), EX["curl"])
    assert _summary(events) == (
        [(1, side, n) for n in range(1, 5) for side in ("left", "right")] + [("idle", {"left": 4, "right": 4})]
    )
    assert [e.count for e in events if isinstance(e, RepCounted)] == list(range(1, 9))


def test_alternating_curls_seen_only_from_the_side_count_the_near_arm_once():
    """In the side view the far (left) arm is hidden behind the body and the pose model draws it over the near arm,
    less confidently. The near arm's reps count once; the far arm's own reps are not seen in 2D (3D fusion counts
    them: tests/test_fuse.py)."""
    _, left, right = alternating_profile(4, rest=170, far=40)
    seq = _curls(left, right)
    for j in ARM:
        seq.kps[:, KP[f"left_{j}"], :2] = seq.kps[:, KP[f"right_{j}"], :2]
        seq.kps[:, KP[f"left_{j}"], 2] = 0.5
    reps = [e for e in count_live(seq, EX["curl"]) if isinstance(e, RepCounted)]
    assert [(e.side, e.count_by_side) for e in reps] == [("right", {"left": 0, "right": n}) for n in range(1, 5)]


FPS = 30.0


def _cycle(rest, far, n):
    u = np.arange(n) / n
    return rest - (rest - far) * (1 - np.cos(2 * np.pi * u)) / 2


def _two_arms(left, right, left_conf=0.9, right_conf=0.9, seed=0):
    t = np.arange(len(left)) / FPS
    seq = sequence_for_signal("elbow_angle", t, right, side="right", conf=right_conf, noise_px=1.0, seed=seed)
    other = sequence_for_signal("elbow_angle", t, left, side="left", conf=left_conf, noise_px=1.0, seed=seed + 1)
    arm = [KP[f"left_{j}"] for j in ARM]
    seq.kps[:, arm] = other.kps[:, arm]
    return seq


def _full_by_side(seq, slug):
    by_side = {"left": 0, "right": 0}
    for e in count_live(seq, EX[slug]):
        if isinstance(e, RepCounted) and not e.rep.partial:
            by_side[e.side] += 1
    return by_side


def _six(rest, far, rep_seconds, hold_frames):
    n = int(rep_seconds * FPS)
    reps = [np.concatenate([_cycle(rest, far, n), np.full(hold_frames, float(rest))]) for _ in range(6)]
    return np.concatenate([np.full(30, float(rest)), *reps, np.full(300, float(rest))])


@pytest.mark.parametrize("lag", [0, 2, 3, 4, 6])
def test_one_movement_seen_on_both_sides_a_few_frames_apart_counts_once(lag):
    """Both lanes see the same 6 movements, one a few frames behind the other (reviewer's probe: 6 frames apart
    counted L6/R5, 3 apart L6/R0). Each movement counts once, on whichever lane completes it first. (Real two-arm
    curls together are not counted per arm: curls are alternating, Decision 19.)"""
    left = _six(170, 40, 1.8, 15)
    by_side = _full_by_side(_two_arms(left, np.roll(left, lag)), "curl")
    assert sum(by_side.values()) == 6, by_side


@pytest.mark.parametrize("seed", range(4))
@pytest.mark.parametrize("lead", [-4, 0, 4])
def test_a_jittery_mirrored_far_arm_does_not_double_count(seed, lead):
    """The pose model's guess of the hidden far arm: the near arm's rows, less confident (0.7), 10 px jitter, a few
    frames ahead or behind (reviewer's probes: 4 frames ahead counted L5/R6, then L3/R3 or L5/R1). Every rep is the
    working (right) arm's: the jitter must not make the mirror look like the arm that moved more."""
    rows = _six(165, 75, 1.6, 20)
    seq = _two_arms(np.roll(rows, lead), rows, left_conf=0.7, right_conf=0.9, seed=seed)
    rng = np.random.default_rng(100 + seed)
    for j in ARM:
        seq.kps[:, KP[f"left_{j}"], :2] += rng.normal(0.0, 10.0, (len(rows), 2))
    assert _full_by_side(seq, "dumbbell_row") == {"left": 0, "right": 6}


@pytest.mark.parametrize("overlap", [0.0, 0.25, 0.4, 0.5, 0.6, 0.75])
def test_alternating_curls_that_overlap_count_each_arm(overlap):
    """Each arm's curl starts `overlap` of a rep before the other arm's ends: different movements, both counted."""
    n = int(1.6 * FPS)
    step = int(round(n * (1 - overlap)))
    total = step * 8 + n + 12 * 30
    left, right = np.full(total, 170.0), np.full(total, 170.0)
    for i in range(8):
        arm = left if i % 2 == 0 else right
        arm[15 + i * step : 15 + i * step + n] = _cycle(170, 40, n)
    assert _full_by_side(_two_arms(left, right), "curl") == {"left": 4, "right": 4}


def test_a_gap_in_the_signal_does_not_spike_the_arm_activity():
    """One value after a gap, 50 deg from the last one before it, is not a burst of movement: the arm's activity
    stays near zero until the arm is seen over a range for a while."""
    lane = _Lane(EX["curl"])
    for i in range(60):
        lane.update(i / FPS, 170.0, 0.9)
    for i in range(60, 90):
        lane.update(i / FPS, math.nan, 0.0)
    lane.update(90 / FPS, 120.0, 0.9)
    assert lane.activity < 0.1 * 50.0 * 0.9


def test_jitter_is_not_movement_in_the_arm_activity():
    """A still arm drawn with 10 deg of jitter at high confidence scores well below an arm that really moves, less
    confidently (the summed |change| of the jitter used to beat it)."""
    rng = np.random.default_rng(0)
    still, moving = _Lane(EX["dumbbell_row"]), _Lane(EX["dumbbell_row"])
    profile = _cycle(165, 75, int(1.6 * FPS))
    for i in range(len(profile)):
        still.update(i / FPS, 165.0 + rng.normal(0.0, 10.0), 0.9)
        moving.update(i / FPS, profile[i], 0.7)
    assert still.activity < 0.5 * moving.activity


# sides: both (bench press, chest fly). Once, the pose model scored both wrists about the same (0.47-0.61), so
# `either` chose the arm at random per set, and the far arm, seen from above the bench, read a lockout of only
# 0.65-0.92 torso lengths: a set counted from it counted nothing. Both arms are counted, each movement once.


def _bench(left, right, left_conf=0.6, right_conf=0.6, seed=0):
    """One 2D sequence with both arms' wrist heights: `left` the near arm, `right` the far one."""
    t = np.arange(len(left)) / 30.0
    seq = sequence_for_signal("wrist_height", t, left, side="left", conf=left_conf, noise_px=1.0, seed=seed)
    other = sequence_for_signal("wrist_height", t, right, side="right", conf=right_conf, noise_px=1.0, seed=seed + 1)
    arm = [KP[f"right_{j}"] for j in ("shoulder", "wrist", "hip")]
    seq.kps[:, arm] = other.kps[:, arm]
    return lay_down(seq)  # pressed lying down


def _far(near, top=0.7, bottom=0.3):
    """The far arm's view of the same press: squeezed into top..bottom (it never reaches lockout's 0.75)."""
    lo, hi = near.min(), near.max()
    return bottom + (near - lo) / (hi - lo) * (top - bottom)


def _counted(events):
    return [(e.count, e.partial_count, e.side) for e in events if isinstance(e, RepCounted)]


def test_bench_counts_the_near_arm_when_the_far_arm_scores_higher():
    _, near = rep_profile(5, rest=0.95, far=0.2)
    seq = _bench(near, _far(near), left_conf=0.5, right_conf=0.62)  # the far arm more confident, as seen once
    ex = EX["bench_press"]
    assert _counted(count_live(seq, ex)) == [(n, 0, "left") for n in range(1, 6)]
    either = dataclasses.replace(ex, sides="either")
    assert _counted(count_live(seq, either)) == []  # what `either` did: it took the far arm and counted nothing


def test_bench_counts_each_press_once_when_both_arms_complete_it():
    _, near = rep_profile(5, rest=0.95, far=0.2)
    far = np.roll(_far(near, top=0.9, bottom=0.25), 4)  # the far arm reaches lockout too, 4 frames later
    events = count_live(_bench(near, far), EX["bench_press"])
    assert [c for c, _, _ in _counted(events)] == [1, 2, 3, 4, 5]
    assert all(e.count_by_side is None for e in events if isinstance(e, RepCounted))  # one count, not L n / R n


def test_a_press_the_far_arm_sees_short_is_not_reported_partial():
    """The far arm's squeezed view of a full press stops short of full range and may complete first; the near arm
    moved more, so it is its rep: one full rep, no partial."""
    _, near = rep_profile(5, rest=0.95, far=0.2)
    far = np.roll(_far(near, top=0.9, bottom=0.62), -3)  # bottoms short of full_rom 0.55, completing 3 frames early
    events = count_live(_bench(near, far), EX["bench_press"])
    assert _counted(events) == [(n, 0, "left") for n in range(1, 6)]


def test_the_far_arms_rejections_are_not_reported_while_the_near_arm_counts():
    _, near = rep_profile(5, rest=0.95, far=0.2)
    far = _far(near, top=0.8, bottom=0.3)
    far[:45] = 0.3  # the far arm starts at the bottom: its first cycle "started at the far end"
    events = count_live(_bench(near, far), EX["bench_press"])
    assert _counted(events) == [(n, 0, "left") for n in range(1, 6)]
    assert not [e for e in events if isinstance(e, RepRejected)]


def test_a_press_the_near_arm_did_not_see_counts_from_the_far_arm():
    """Touch-and-go presses (0.3 s at the top); the near arm unseen through the third. Its previous press, still just
    before, must not make it the owner of a press it did not see."""
    t, near = rep_profile(6, rest=0.95, far=0.2, rep_seconds=1.6, hold_seconds=0.3)
    seq = _bench(near, _far(near, top=0.85, bottom=0.3))
    hidden = (t >= 0.3 + 2 * 1.9 - 0.1) & (t <= 0.3 + 3 * 1.9)
    for joint in ("left_shoulder", "left_wrist", "left_hip"):
        seq.kps[hidden, KP[joint], 2] = 0.0
    events = count_live(seq, EX["bench_press"])
    assert [(c, s) for c, _, s in _counted(events)] == [(1, "left"), (2, "left"), (3, "right"), (4, "left"),
                                                        (5, "left"), (6, "left")]  # fmt: skip


def test_the_far_arm_outside_the_image_is_not_reported_while_the_near_arm_counts():
    _, near = rep_profile(5, rest=0.95, far=0.2)
    seq = _bench(near, _far(near, top=0.8, bottom=0.3))
    seq.kps[:, KP["right_wrist"], 0] = -40.0  # the pose model's guess for the hidden far wrist, off the image
    events = count_live(seq, EX["bench_press"])
    assert _counted(events) == [(n, 0, "left") for n in range(1, 6)]
    assert not [e for e in events if isinstance(e, RepRejected)]
