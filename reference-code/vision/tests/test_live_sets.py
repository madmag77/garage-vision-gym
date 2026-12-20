import numpy as np

from gymvision.exercises import load_exercises
from gymvision.keypoints import KP, KeypointSequence
from gymvision.live.counter import LiveCounter, RepCounted, SetIdle, count_live
from gymvision.signals import side_values

from synthetic import rep_profile, sequence_for_signal

EX = load_exercises()
FPS = 30.0


def _hold(value, seconds):
    return np.full(int(round(seconds * FPS)), float(value))


def _ramp(a, b, seconds):
    u = np.arange(int(round(seconds * FPS))) / (seconds * FPS)
    return a + (b - a) * (1 - np.cos(np.pi * u)) / 2


def _seq(name, *parts, nobody=()):
    """Join signal segments at 30 fps; `nobody` lists (start, end) seconds with no person in view."""
    values = np.concatenate(parts)
    t = np.arange(len(values)) / FPS
    seq = sequence_for_signal(name, t, values, noise_px=1.0)
    for start, end in nobody:
        seq.kps[(t >= start) & (t < end)] = np.nan
    return seq


def _summary(events):
    return [
        ("rep", e.set_index, e.count) if isinstance(e, RepCounted) else ("idle", e.set_index, e.reason, e.count)
        for e in events
        if isinstance(e, RepCounted | SetIdle)
    ]


def test_a_long_rest_between_two_sets_starts_a_new_set():
    _, set1 = rep_profile(5, rest=175, far=80)
    _, set2 = rep_profile(3, rest=175, far=80)
    events = count_live(_seq("knee_angle", set1, _hold(175, 20), set2), EX["squat"])
    assert _summary(events) == [
        ("rep", 1, 1), ("rep", 1, 2), ("rep", 1, 3), ("rep", 1, 4), ("rep", 1, 5),
        ("idle", 1, "no_rep", 5),
        ("rep", 2, 1), ("rep", 2, 2), ("rep", 2, 3),
    ]  # fmt: skip


def test_a_rep_in_progress_at_the_8_s_mark_is_not_cut():
    # each rep's descent starts about 7 s after the previous rep was counted, so the 8 s mark falls mid-rep
    _, values = rep_profile(3, rest=175, far=80, hold_seconds=7.0)
    events = count_live(_seq("knee_angle", values), EX["squat"])
    assert _summary(events) == [("rep", 1, 1), ("rep", 1, 2), ("rep", 1, 3)]


def test_nobody_in_view_ends_the_set():
    _, set1 = rep_profile(2, rest=175, far=80)
    _, set2 = rep_profile(2, rest=175, far=80)
    gap = _hold(175, 5)
    t_gap = len(set1) / FPS
    events = count_live(_seq("knee_angle", set1, gap, set2, nobody=[(t_gap, t_gap + 5)]), EX["squat"])
    assert _summary(events) == [
        ("rep", 1, 1), ("rep", 1, 2), ("idle", 1, "person_absent", 2), ("rep", 2, 1), ("rep", 2, 2),
    ]  # fmt: skip


def test_hidden_signal_joints_are_not_an_absence():
    _, values = rep_profile(3, rest=175, far=80, hold_seconds=4.0)
    seq = _seq("knee_angle", values)
    hidden = (seq.t > 2.5) & (seq.t < 6.5)  # holds and part of rep 1: the knee is hidden, the person is there
    seq.kps[hidden, :, 2] = 0.1
    assert [e for e in count_live(seq, EX["squat"]) if isinstance(e, SetIdle)] == []


def test_a_press_from_the_rack_counts_in_every_set():
    # press: rest = overhead (high). Each set starts with the bar at the shoulders (far end), and between the sets
    # the bar is racked at the shoulders for 12 s.
    _, set1 = rep_profile(2, rest=1.2, far=0.0, start_at_far=True)
    _, set2 = rep_profile(2, rest=1.2, far=0.0, start_at_far=True)
    rack = np.concatenate([_ramp(1.2, 0.0, 1.0), _hold(0.0, 12.0)])
    seq = _seq("wrist_height", set1, rack, set2)
    events = count_live(seq, EX["overhead_press"])
    reps = [e for e in events if isinstance(e, RepCounted)]
    assert [(e.set_index, e.count) for e in reps] == [(1, 1), (1, 2), (1, 3), (2, 1), (2, 2), (2, 3)]
    set2_start = (len(set1) + len(rack)) / FPS
    first_of_set2 = next(e for e in reps if e.set_index == 2)
    assert first_of_set2.rep.t_start >= set2_start  # timed from its own rise, not from the end of set 1


def test_a_command_reset_ends_the_set_once():
    counter = LiveCounter(EX["squat"])
    t, values = rep_profile(2, rest=175, far=80)
    seq = sequence_for_signal("knee_angle", t, values)
    for ti, kps in zip(seq.t, seq.kps):
        counter.update(float(ti), side_values(kps, "knee_angle"), kps)
    first = counter.reset(10.0, "command")
    assert [(e.set_index, e.reason, e.count) for e in first] == [(1, "command", 2)]
    assert counter.reset(11.0, "command") == []  # an empty set ends silently
    assert (counter.set_index, counter.count) == (2, 0)


def test_an_empty_stream_never_reports_idle():
    seq = _seq("knee_angle", _hold(175, 30))
    assert count_live(seq, EX["squat"]) == []


def test_the_body_side_is_chosen_afresh_in_each_set():
    """The counter starts each set as at the start, side choice included: a lifter who leaves after a set and comes
    back facing the other way is counted from the side now nearer, even when the far side is only a little less
    confident (within the selector's switch margin) and would otherwise keep the old side."""
    _, set1 = rep_profile(3, rest=175, far=80)
    first = _seq("knee_angle", set1, _hold(175, 5))
    first.kps[len(set1) :] = np.nan  # nobody in view for 5 s: the set ends
    _, set2 = rep_profile(3, rest=175, far=80)
    t2 = np.arange(len(set2)) / FPS
    second = sequence_for_signal("knee_angle", t2, set2, side="right", conf=0.85, noise_px=1.0)
    still = sequence_for_signal("knee_angle", t2, np.full(len(t2), 175.0), conf=0.8, noise_px=1.0, seed=1)
    leg = [KP[f"left_{j}"] for j in ("hip", "knee", "ankle")]
    second.kps[:, leg] = still.kps[:, leg]  # the far (left) leg, standing, a little less confident
    kps = np.concatenate([first.kps, second.kps])
    seq = KeypointSequence(t=np.arange(len(kps)) / FPS, kps=kps, width=1080, height=1920)
    events = count_live(seq, EX["squat"])
    assert _summary(events) == [
        ("rep", 1, 1), ("rep", 1, 2), ("rep", 1, 3), ("idle", 1, "person_absent", 3),
        ("rep", 2, 1), ("rep", 2, 2), ("rep", 2, 3),
    ]  # fmt: skip
    assert [e.side for e in events if isinstance(e, RepCounted)] == ["left"] * 3 + ["right"] * 3


def test_an_exercise_can_wait_longer_before_its_set_ends():
    """Deadlifts are reset on the floor between pulls: once pauses inside a set reached 8.2 s, and the 8 s
    default split a set. The deadlift waits set_gap_seconds (15 s) instead, and so does the squat (a 10.4 s breather
    split a set once); other exercises keep 8 s."""
    ex = EX["deadlift"]
    assert ex.set_gap_seconds == 15.0 and EX["squat"].set_gap_seconds == 15.0
    assert EX["bench_press"].set_gap_seconds is None
    _, pulls = rep_profile(2, rest=60, far=175, hold_seconds=10.0)  # 10 s on the floor before and between pulls
    _, more = rep_profile(1, rest=60, far=175, hold_seconds=1.0)
    events = count_live(_seq("hip_angle", pulls, _hold(60, 20), more), ex)
    assert _summary(events) == [
        ("rep", 1, 1), ("rep", 1, 2), ("idle", 1, "no_rep", 2), ("rep", 2, 1),
    ]  # fmt: skip


def _idle_after_last_rep(events):
    last = [e for e in events if isinstance(e, RepCounted)][-1]
    idle = [e for e in events if isinstance(e, SetIdle)]
    assert [(e.reason, e.count) for e in idle] == [("no_rep", last.count)]
    return idle[0].t - last.t


def test_a_deadlift_set_ends_soon_after_the_lifter_stands_up_from_the_bar():
    """Recorded: after the last pull the lifter stood up 2 s later and stayed standing; standing tall looks like a
    lockout in progress, so the set ended 15 s after standing up (17 s after the last pull) and the lifter ended every
    set by hand first. Standing longer than any pull (max_rep_seconds, 8 s) can only be rejected, so the set ends on
    the usual 8 s: about 10 s after the last pull here."""
    _, pulls = rep_profile(2, rest=60, far=175, hold_seconds=3.0)
    seq = _seq("hip_angle", pulls[: -int(3 * FPS)], _hold(60, 2), _ramp(60, 175, 1.0), _hold(175, 20))
    gap = _idle_after_last_rep(count_live(seq, EX["deadlift"]))
    assert 9.5 <= gap <= 11.5


def test_a_deadlifter_who_stays_down_at_the_bar_waits_the_long_set_gap():
    _, pulls = rep_profile(2, rest=60, far=175, hold_seconds=3.0)
    gap = _idle_after_last_rep(count_live(_seq("hip_angle", pulls, _hold(60, 20)), EX["deadlift"]))
    assert 14.5 <= gap <= 15.5


def test_a_slow_pull_held_at_the_top_after_a_long_reset_keeps_the_set():
    # 7 s down at the bar, then a pull held 5 s at lockout: 7 + 6 s since the last rep, but the pull (7 s) is still
    # shorter than max_rep_seconds, so it is not cut
    _, first = rep_profile(1, rest=60, far=175, hold_seconds=2.0)
    slow = np.concatenate([_hold(60, 7), _ramp(60, 175, 1.0), _hold(175, 5), _ramp(175, 60, 1.0)])
    events = count_live(_seq("hip_angle", first, slow, _hold(60, 20)), EX["deadlift"])
    assert _summary(events) == [("rep", 1, 1), ("rep", 1, 2), ("idle", 1, "no_rep", 2)]
