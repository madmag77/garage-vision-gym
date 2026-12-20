"""LiveCounter measures each exercise's form checks on every counted rep and sends them as RepCounted.metrics. A
check at rest_peak (a press's lockout, after the rep is counted) holds the rep's event until the peak has passed, at
most 1 s; counting itself is unchanged."""

from dataclasses import replace

import numpy as np
import pytest

from gymvision.checks import LATE_MOMENTS, Measure, parse_checks
from gymvision.exercises import load_exercises
from gymvision.keypoints import KP, KeypointSequence
from gymvision.live import counter as live_counter
from gymvision.live.coordinator import Coordinator
from gymvision.live.counter import (
    FRAME_DELAY_SECONDS,
    HOLD_SECONDS,
    LANDING_SECONDS,
    LATE_TIMEOUTS,
    LiveCounter,
    RepCounted,
    RepRejected,
    SetIdle,
    count_live,
)
from gymvision.live.events import ListSink
from gymvision.live.frames import PoseFrame
from gymvision.measures import measure_checks
from gymvision.signals import side_values

from synthetic import rep_profile, sequence_for_signal

EX = load_exercises()

PEAK_YAML = """
exercises:
  press:
    name: Press
    category: barbell
    signal: wrist_height
    views: side_only
    smoothing: {beta: 0.5}
    counter: {rest_threshold: 0.75, far_threshold: 0.4, full_rom_threshold: 0.25, min_rep_seconds: 0.5}
    checks:
      top: {label: Top, measure: {of: wrist_height, at: rest_peak}, unit: °, digits: 2, aim: {min: 0.9}, missed: Low}
  plain:
    name: Plain
    category: barbell
    signal: wrist_height
    views: side_only
    smoothing: {beta: 0.5}
    counter: {rest_threshold: 0.75, far_threshold: 0.4, full_rom_threshold: 0.25, min_rep_seconds: 0.5}
"""


@pytest.fixture
def press(tmp_path):
    path = tmp_path / "ex.yaml"
    path.write_text(PEAK_YAML)
    return load_exercises(path)


def _press_seq(n=3):
    t, v = rep_profile(n, rest=0.95, far=0.15, rep_seconds=2.0, hold_seconds=1.0)
    return sequence_for_signal("wrist_height", t, v, side="right", noise_px=1.0)


def _run(ex, seq):
    """(frame time, event) for every event, in order."""
    counter = LiveCounter(ex, frame_size=(seq.width, seq.height))
    out = []
    for t, kps in zip(seq.t, seq.kps):
        out += [(float(t), e) for e in counter.update(float(t), side_values(kps, ex.signal), kps)]
    return counter, out


@pytest.mark.parametrize(
    ("slug", "keys"),
    [("dumbbell_row", ["lowering", "twist"]), ("overhead_press", ["lean_back", "lockout"]),
     ("deadlift", ["hips_first", "lowering"]), ("squat", ["depth", "descent", "lean"]),
     ("bench_press", ["lockout"]), ("chest_fly", ["lowering", "depth"]), ("romanian_deadlift", [])],
)  # fmt: skip
def test_the_yaml_declares_the_checks(slug, keys):
    assert [c.key for c in EX[slug].checks] == keys


def test_a_rest_peak_check_measures_the_lockout_after_the_rep(press):
    _, events = _run(press["press"], _press_seq())
    reps = [e for _, e in events if isinstance(e, RepCounted)]
    assert [e.count for e in reps] == [1, 2, 3]
    assert [e.metrics["top"] for e in reps] == pytest.approx([0.95] * 3, abs=0.05)


def test_the_held_event_goes_out_within_the_hold(press):
    _, events = _run(press["press"], _press_seq())
    for frame_t, e in events:
        if isinstance(e, RepCounted):
            assert e.t <= frame_t <= e.t + HOLD_SECONDS + 1 / 30 + 1e-9
            assert e.t == e.rep.t_end  # times unchanged: only the event is later


def test_holding_changes_no_count_and_no_set_timing(press):
    seq = _press_seq()
    _, held = _run(press["press"], seq)
    _, plain = _run(press["plain"], seq)

    def summary(evs):
        return [(type(e).__name__, e.t, getattr(e, "count", None)) for _, e in evs]

    assert summary(held) == summary(plain)
    assert all(e.metrics == {} for _, e in plain if isinstance(e, RepCounted))


def test_a_reset_sends_the_held_rep_before_the_set_ends(press):
    ex = press["press"]
    seq = _press_seq(1)
    counter = LiveCounter(ex, frame_size=(seq.width, seq.height))
    events = []
    for t, kps in zip(seq.t, seq.kps):
        evs = counter.update(float(t), side_values(kps, ex.signal), kps)
        if counter.count == 1:  # the frame that counted it: the event is held
            assert not any(isinstance(e, RepCounted) for e in evs)
            events = counter.reset(float(t) + 0.01)
            break
    assert [type(e) for e in events] == [RepCounted, SetIdle]


def test_exercises_without_a_late_moment_are_not_held():
    t, v = rep_profile(3, rest=165, far=75)
    seq = sequence_for_signal("elbow_angle", t, v, side="left", noise_px=1.0)
    counter = LiveCounter(EX["dumbbell_row"])
    for ti, kps in zip(seq.t, seq.kps):
        for e in counter.update(float(ti), side_values(kps, "elbow_angle"), kps):
            if isinstance(e, RepCounted):
                assert e.t == pytest.approx(float(ti))  # sent on the frame that completed it


def _ramp(a, b, seconds, fps=30.0):
    u = np.arange(int(round(seconds * fps))) / (seconds * fps)
    return a + (b - a) * (1 - np.cos(np.pi * u)) / 2


def _hold(value, seconds, fps=30.0):
    return np.full(int(round(seconds * fps)), float(value))


def test_leave_far_is_when_the_hips_leave_lockout_after_its_hold():
    """Hip angle: the floor (60, rest) -> lockout (175) held 1.5 s -> down over 1.2 s. The rep is counted at the
    rest threshold (115), about 0.62 s into the way down; lockout is left (within 3.5 deg of 175) about 0.13 s in. So
    leave_far to end is about 0.5 s, whatever the hold, which t_end - t_far would include. (The deadlift's lowering
    runs on to the bar's landing: test_the_deadlift_is_reported_when_the_bar_lands_and_times_the_whole_lowering.)"""
    timed = parse_checks("deadlift", {"lowering": {"label": "Lowering", "measure": {"time_s": ["leave_far", "end"]},
                                                   "unit": "s", "aim": {"min": 1.0}, "missed": "Fast"}})  # fmt: skip
    pull = np.concatenate([_ramp(60, 175, 0.8), _hold(175, 1.5), _ramp(175, 60, 1.2), _hold(60, 1.5)])
    values = np.concatenate([_hold(60, 1.0), pull, pull])
    t = np.arange(len(values)) / 30.0
    seq = sequence_for_signal("hip_angle", t, values, side="right", noise_px=0.5)
    reps = [e for e in count_live(seq, replace(EX["deadlift"], checks=timed)) if isinstance(e, RepCounted)]
    assert len(reps) == 2
    for e in reps:
        assert e.metrics["lowering"] == pytest.approx(0.5, abs=0.2)


def test_a_recording_that_ends_during_the_hold_still_sends_its_last_rep(press):
    """count_live flushes the held rep at the end without ending the set (no SetIdle), so offline counts match."""
    seq = _press_seq()
    _, events = _run(press["press"], seq)
    last_end = [e for _, e in events if isinstance(e, RepCounted)][-1].t
    cut = seq.t <= last_end + 0.05  # the recording stops before the lockout has passed
    short = type(seq)(t=seq.t[cut], kps=seq.kps[cut], width=seq.width, height=seq.height)
    out = count_live(short, press["press"])
    assert [type(e) for e in out] == [RepCounted] * 3
    assert [e.count for e in out] == [1, 2, 3]


def _pull_kps(tilt, hip_angle, wrist_y, wrist_x=None, seed=0):
    """Right-side deadlift frames: hip fixed at (500, 800), a 200 px torso `tilt` degrees forward of vertical, the
    knee 200 px from the hip at `hip_angle` from the shoulder, the wrist (bar) at height `wrist_y` and at `wrist_x`
    (default: straight up and down at x 560, no drift); 0.5 px of noise. The other side is unconfident, as in
    sequence_for_signal."""
    n = len(tilt)
    kps = np.zeros((n, 26, 3))
    kps[:, :, :2], kps[:, :, 2] = 50.0, 0.1
    hip = np.array([500.0, 800.0])
    a, k = np.radians(tilt), np.radians(tilt + hip_angle)
    joints = {
        "hip": np.tile(hip, (n, 1)),
        "shoulder": hip + 200.0 * np.stack([np.sin(a), -np.cos(a)], axis=1),
        "knee": hip + 200.0 * np.stack([np.sin(k), -np.cos(k)], axis=1),
        "wrist": np.stack([np.full(n, 560.0) if wrist_x is None else wrist_x, wrist_y], axis=1),
    }
    rng = np.random.default_rng(seed)
    for name, xy in joints.items():
        kps[:, KP[f"right_{name}"], :2] = xy + rng.normal(0.0, 0.5, (n, 2))
        kps[:, KP[f"right_{name}"], 2] = 0.9
    return kps


def _pulls(n=2, tip=8.0, lower_s=1.2, floor_s=3.0, first_drift_px=0.0, first_hold_s=1.0):
    """Set-up on the floor (hip angle 60, torso 65 deg, bar at y 1150, below the knee) for 1.5 s; then n pulls: the
    bar leaves the floor and reaches the knee (y 940) over 0.5 s while the hips shoot up: the hip angle barely opens
    (60 -> 70) and the torso tips `tip` degrees over; then the hips extend to lockout (175, upright, bar at y 900)
    over 0.9 s; held 1 s; down over `lower_s`; `floor_s` on the floor before the next. The first pull's bar moves
    `first_drift_px` sideways on the way to lockout and back on the way down (over 70 px: rejected as bar_drift), and
    its lockout is held `first_hold_s` (8 s: the pull lasts longer than max_rep_seconds, rejected as too_long)."""
    setup = (65.0, 60.0, 1150.0, 560.0)

    def pull(drift, hold):  # (seconds, tilt, hip angle, wrist y, wrist x) at each phase's end; cosine ramps from the
        return [  # previous phase's
            (0.5, 65.0 + tip, 70.0, 940.0, 560.0),
            (0.9, 0.0, 175.0, 900.0, 560.0 + drift),
            (hold, 0.0, 175.0, 900.0, 560.0 + drift),
            (lower_s, *setup),
            (floor_s, *setup),
        ]

    cols = [[_hold(v, 1.5)] for v in setup]
    prev = setup
    for seconds, *end in pull(first_drift_px, first_hold_s) + pull(0.0, 1.0) * (n - 1):
        for i in range(4):
            cols[i].append(_ramp(prev[i], end[i], seconds))
        prev = end
    tilt, hip_angle, wrist_y, wrist_x = (np.concatenate(c) for c in cols)
    t = np.arange(len(tilt)) / 30.0
    return KeypointSequence(t=t, kps=_pull_kps(tilt, hip_angle, wrist_y, wrist_x), width=1080, height=1920)


def test_hips_first_is_the_torso_tipping_over_while_the_bar_comes_off_the_floor():
    reps = [e for e in count_live(_pulls(tip=8.0), EX["deadlift"]) if isinstance(e, RepCounted)]
    assert len(reps) == 2
    assert [e.metrics["hips_first"] for e in reps] == pytest.approx([8.0, 8.0], abs=1.5)
    upright = [e for e in count_live(_pulls(tip=0.0), EX["deadlift"]) if isinstance(e, RepCounted)]
    assert [e.metrics["hips_first"] for e in upright] == pytest.approx([0.0, 0.0], abs=1.0)


def test_plateau_noise_does_not_pass_the_peak(press):
    """At the lockout the wrist only jitters (0.01 torso lengths): that is not the peak passing. The event goes out at
    HOLD_SECONDS (the next lowering starts 1.3 s after t_end), and the lockout is read on the plateau."""
    t, v = rep_profile(3, rest=0.95, far=0.15, rep_seconds=2.0, hold_seconds=1.0)
    v = v + np.random.default_rng(1).normal(0.0, 0.01, len(v))
    seq = sequence_for_signal("wrist_height", t, v, side="right", noise_px=0.0)
    _, events = _run(press["press"], seq)
    reps = [(frame_t, e) for frame_t, e in events if isinstance(e, RepCounted)]
    assert [e.count for _, e in reps] == [1, 2, 3]
    for frame_t, e in reps:
        assert e.t + HOLD_SECONDS - 1e-9 <= frame_t <= e.t + HOLD_SECONDS + 1 / 30 + 1e-9
        assert e.metrics["top"] == pytest.approx(0.95, abs=0.02)


def test_the_next_lowering_passes_the_peak(press):
    """A short lockout: the bar comes down 0.5 s after the top, well before HOLD_SECONDS; the event goes out once it
    has dropped by PEAK_DROP_FRACTION of the band, before the rep counter has even left rest."""
    t, v = rep_profile(3, rest=0.95, far=0.15, rep_seconds=2.0, hold_seconds=0.3)
    seq = sequence_for_signal("wrist_height", t, v, side="right", noise_px=0.0)
    counter, events = _run(press["press"], seq)
    events += [(float(seq.t[-1]), e) for e in counter.flush(float(seq.t[-1]))]  # the third: no lowering after it
    reps = [(frame_t, e) for frame_t, e in events if isinstance(e, RepCounted)]
    assert [e.count for _, e in reps] == [1, 2, 3]
    for (frame_t, e), (_, after) in zip(reps, reps[1:]):
        assert frame_t - e.t < HOLD_SECONDS - 0.2
        assert frame_t <= after.rep.t_start  # the next rep had not left rest: the drop passed the peak
        assert e.metrics["top"] == pytest.approx(0.95, abs=0.02)


@pytest.mark.parametrize(("floor_s", "rest"), [(0.0, 1.2), (0.8, 2.0)])
def test_hips_first_with_short_rests_is_as_with_long_ones(floor_s, rest):
    """With a short rest the 3 s before a pull reach back into the previous pull's lowering, which must not be taken
    for the floor (it would put the bar off the floor in the middle of its rise, and the tip there is 0)."""

    def run(floor_s):
        reps = [e for e in count_live(_pulls(n=4, lower_s=0.8, floor_s=floor_s), EX["deadlift"])
                if isinstance(e, RepCounted)]  # fmt: skip
        return reps

    long, short = run(3.0), run(floor_s)
    assert len(short) == len(long) == 4
    assert [b.rep.t_start - a.rep.t_end for a, b in zip(short, short[1:])] == pytest.approx([rest] * 3, abs=0.15)
    assert [e.metrics["hips_first"] for e in long] == pytest.approx([7.0] * 4, abs=1.5)
    assert [e.metrics["hips_first"] for e in short] == pytest.approx([e.metrics["hips_first"] for e in long], abs=1.0)


@pytest.mark.parametrize(
    ("code", "first"),
    [("bar_drift", {"first_drift_px": 150.0}),  # rejected by LiveCounter once its rep counter counted it
     ("too_long", {"first_hold_s": 8.0})],  # rejected by the lane's rep counter itself
)  # fmt: skip
def test_a_rejected_pull_bounds_the_next_floor_as_a_counted_one_does(monkeypatch, code, first):
    """A pull rejected (for bar drift, or too long) and then, 1.5 s later, a counted one: the counted pull's floor is
    looked for from the rejected pull's t_end (prev_end), as after a counted pull, so a short rest does not reach back
    into the rejected pull's lowering. These smooth synthetic pulls sit on the floor long enough that a 3 s window
    finds it either way (hips_first: as the pull alone), so the prev_end handed to the measures is checked too."""
    seen = []

    def spy(frames, checks):
        seen.append(frames.moments["prev_end"])
        return measure_checks(frames, checks)

    monkeypatch.setattr(live_counter, "measure_checks", spy)
    events = count_live(_pulls(n=2, lower_s=0.8, floor_s=0.3, **first), EX["deadlift"])
    rejected = [e for e in events if isinstance(e, RepRejected)]
    reps = [e for e in events if isinstance(e, RepCounted)]
    assert [e.code for e in rejected] == [code]
    assert len(reps) == 1
    assert reps[0].rep.t_start - rejected[0].t == pytest.approx(1.5, abs=0.15)
    assert seen == [rejected[0].t]
    alone = [e for e in count_live(_pulls(n=1, lower_s=0.8), EX["deadlift"]) if isinstance(e, RepCounted)]
    assert reps[0].metrics["hips_first"] == pytest.approx(alone[0].metrics["hips_first"], abs=1.0)


EACH_YAML = """
exercises:
  curl_top:
    name: Curl top
    category: dumbbell
    signal: elbow_angle
    views: 3d
    sides: each
    counter: {rest_threshold: 140, far_threshold: 90, full_rom_threshold: 60, min_rep_seconds: 0.5}
    checks:
      top: {label: Top, measure: {of: elbow_angle, at: rest_peak}, unit: °, aim: {min: 160}, missed: Low}
"""


def test_held_reps_go_out_in_the_order_they_were_counted(tmp_path):
    """sides: each: the left arm's rep holds for its flat lockout (1 s); the right arm's, a faster one counted just
    after it, passes its peak at once (it goes straight into another rep). It still goes out after the left's."""
    path = tmp_path / "ex.yaml"
    path.write_text(EACH_YAML)
    ex = load_exercises(path)["curl_top"]
    n_cycle = 60  # a 2 s rest -> far -> rest cycle: 165 -> 75 -> 165
    cycle = 165.0 - 90.0 * (1 - np.cos(2 * np.pi * np.arange(n_cycle) / n_cycle)) / 2
    left = np.concatenate([_hold(165, 1.0), cycle, _hold(165, 4.0)])
    fast = 165.0 - 90.0 * (1 - np.cos(2 * np.pi * np.arange(36) / 36)) / 2  # 1.2 s
    right = np.concatenate([_hold(165, 1.8), fast, fast, _hold(165, len(left) / 30.0 - 4.2)])
    t = np.arange(len(left)) / 30.0
    seq = sequence_for_signal("elbow_angle", t, left, side="left", other_conf=0.0)
    other = sequence_for_signal("elbow_angle", t, right, side="right", other_conf=0.0)
    arm = [KP[f"right_{j}"] for j in ("shoulder", "elbow", "wrist")]
    seq.kps[:, arm] = other.kps[:, arm]
    _, events = _run(ex, seq)
    reps = [e for _, e in events if isinstance(e, RepCounted)]
    assert [e.side for e in sorted(reps, key=lambda e: e.t)][:2] == ["left", "right"]
    assert [e.t for e in reps] == sorted(e.t for e in reps)


# The deadlift's lowering is timed from the hips leaving lockout (leave_far: within 3.5 deg of 175, 0.111 of the way
# down the cosine ramp) to the bar back within 10 px (0.05 torso lengths) of the floor (0.874 of the way down: 240 of
# the 250 px). The counter's t_end comes between them, when the hips pass 115 (0.52 of the way down).
LEAVE_U, LAND_U = 0.111, 0.874


def _lowering_starts(n, lower_s, floor_s=3.0):
    """When each _pulls pull starts down from lockout: 1.5 s of set-up, then 0.5 + 0.9 s up and a 1 s hold."""
    return [1.5 + 2.4 + k * (2.4 + lower_s + floor_s) for k in range(n)]


@pytest.mark.parametrize("lower_s", [1.2, 2.0])
def test_the_deadlift_is_reported_when_the_bar_lands_and_times_the_whole_lowering(lower_s):
    seq = _pulls(n=2, lower_s=lower_s)
    _, events = _run(EX["deadlift"], seq)
    reps = [(frame_t, e) for frame_t, e in events if isinstance(e, RepCounted)]
    assert [e.count for _, e in reps] == [1, 2]
    for (frame_t, e), down in zip(reps, _lowering_starts(2, lower_s)):
        assert e.t == e.rep.t_end  # the event's time is the count's, as before
        assert frame_t == pytest.approx(down + LAND_U * lower_s, abs=0.12)  # sent when the bar lands
        assert frame_t - e.t > 0.2
        assert e.metrics["lowering"] == pytest.approx((LAND_U - LEAVE_U) * lower_s, abs=0.1)


def test_waiting_for_the_landing_changes_no_count_and_no_set_timing():
    seq = _pulls(n=3, lower_s=1.2)
    _, held = _run(EX["deadlift"], seq)
    _, plain = _run(replace(EX["deadlift"], checks=()), seq)

    def summary(evs):
        return [(type(e).__name__, e.t, getattr(e, "count", None)) for _, e in evs]

    assert summary(held) == summary(plain)


def _hanging(seq, after):
    """The bar held 60 px (0.3 torso lengths) off the floor from `after` on: it never lands."""
    out = KeypointSequence(t=seq.t, kps=seq.kps.copy(), width=seq.width, height=seq.height)
    w = KP["right_wrist"]
    out.kps[seq.t > after, w, 1] = np.minimum(out.kps[seq.t > after, w, 1], 1090.0)
    return out


def test_a_bar_that_never_lands_is_reported_after_the_landing_timeout_without_a_lowering():
    seq = _pulls(n=1, lower_s=1.2)
    (first,) = [e for e in count_live(seq, EX["deadlift"]) if isinstance(e, RepCounted)]
    _, events = _run(EX["deadlift"], _hanging(seq, first.t))
    ((frame_t, e),) = [(frame_t, e) for frame_t, e in events if isinstance(e, RepCounted)]
    assert e.t + LANDING_SECONDS - 1e-9 <= frame_t <= e.t + LANDING_SECONDS + 1 / 30 + 1e-9
    assert e.metrics["lowering"] is None
    assert e.metrics["hips_first"] is not None


def test_the_next_pull_starting_reports_a_rep_still_waiting_for_its_landing():
    """Touch-and-go with the bar never seen on the floor: the next pull leaves rest about 1.2 s after the first
    pull's t_end and reaches its far end (150 deg) before the landing timeout; the first rep goes out then, before
    anything of the second."""
    seq = _pulls(n=2, lower_s=0.8, floor_s=0.0)
    first = [e for e in count_live(seq, EX["deadlift"]) if isinstance(e, RepCounted)][0]
    _, events = _run(EX["deadlift"], _hanging(seq, first.t))
    reps = [(frame_t, e) for frame_t, e in events if isinstance(e, RepCounted)]
    assert [e.count for _, e in reps] == [1, 2]
    (sent, one), (_, two) = reps
    assert sent < one.t + LANDING_SECONDS - 0.3
    assert two.rep.t_start < sent <= two.rep.t_far
    assert one.metrics["lowering"] is None


def test_offline_counting_gets_a_pull_whose_landing_the_recording_did_not_reach():
    seq = _pulls(n=2, lower_s=1.2)
    last = [e for e in count_live(seq, EX["deadlift"]) if isinstance(e, RepCounted)][-1]
    keep = seq.t <= last.t + 0.1  # stops with the bar still coming down
    cut = KeypointSequence(t=seq.t[keep], kps=seq.kps[keep], width=seq.width, height=seq.height)
    reps = [e for e in count_live(cut, EX["deadlift"]) if isinstance(e, RepCounted)]
    assert [e.count for e in reps] == [1, 2]
    assert reps[-1].metrics["lowering"] is None


def test_every_late_moment_has_a_timeout():
    assert set(LATE_TIMEOUTS) == LATE_MOMENTS


def _chatter(seq, after, angle=125.0, n=4):
    """The hip angle jumps back to `angle` for `n` frames just after `after` (jitter at the rest threshold, as seen
    on the recorded pulls right after t_end): the knee is moved to make that angle with the frame's own torso."""
    out = KeypointSequence(t=seq.t, kps=seq.kps.copy(), width=seq.width, height=seq.height)
    hip, shoulder, knee = (KP[f"right_{j}"] for j in ("hip", "shoulder", "knee"))
    for i in np.flatnonzero(seq.t > after)[:n]:
        up = out.kps[i, shoulder, :2] - out.kps[i, hip, :2]
        tilt = np.arctan2(up[0], -up[1])
        k = tilt + np.radians(angle)
        out.kps[i, knee, :2] = out.kps[i, hip, :2] + 200.0 * np.array([np.sin(k), -np.cos(k)])
    return out


def test_jitter_at_the_rest_threshold_is_not_the_next_pull():
    """The hips flick back over 115 just after the rep is counted: the lane leaves rest for a moment, but no pull has
    started, so the rep still waits for the bar to land and its lowering is timed."""
    seq = _pulls(n=1, lower_s=1.2)
    (plain,) = [e for e in count_live(seq, EX["deadlift"]) if isinstance(e, RepCounted)]
    counter = LiveCounter(EX["deadlift"], frame_size=(seq.width, seq.height))
    jittery = _chatter(seq, plain.t)
    left_rest, out = False, []
    for t, kps in zip(jittery.t, jittery.kps):
        out += [(float(t), e) for e in counter.update(float(t), side_values(kps, "hip_angle"), kps)]
        left_rest |= t > plain.t and counter._lanes[None].counter.phase == "moving"
    assert left_rest  # the jitter did take the lane out of rest
    ((sent, e),) = [(t, e) for t, e in out if isinstance(e, RepCounted)]
    assert e.t == plain.t
    assert sent - e.t > 0.2
    assert e.metrics["lowering"] == pytest.approx(plain.metrics["lowering"], abs=0.05)


def test_the_coordinators_tick_sends_a_rep_held_when_the_side_camera_stopped():
    """The side camera stops 0.1 s after a pull is counted, before the bar lands: no frame comes to release the held
    rep. The coordinator's tick (the wall clock, which frame times are on) sends it once the landing timeout is up,
    plus FRAME_DELAY_SECONDS for frames still on their way; its lowering was never seen, so it is None."""
    seq = _pulls(n=1, lower_s=1.2)
    (counted,) = [e for e in count_live(seq, EX["deadlift"]) if isinstance(e, RepCounted)]
    sink = ListSink()
    coord = Coordinator(EX, sink, cameras=None)
    coord.set_mode("active", "deadlift", now=0.0)
    for i, (t, kps) in enumerate(zip(seq.t, seq.kps)):
        if t > counted.t + 0.1:
            break
        done = float(t) + 0.05  # pose done
        coord.handle(PoseFrame("side", i, float(t), done, kps, seq.width, seq.height, True, 1, 0), now=done)
        coord.tick(now=done)
    due = counted.t + LANDING_SECONDS + FRAME_DELAY_SECONDS
    for now in np.arange(counted.t + 0.2, due - 0.05, 0.1):  # the timer's ticks before then: nothing
        coord.tick(now=float(now))
    assert [e for e in sink.events if e["type"] == "rep"] == []
    coord.tick(now=due + 0.01)
    (rep,) = [e for e in sink.events if e["type"] == "rep"]
    assert rep["t"] == counted.t and rep["count"] == 1
    assert rep["metrics"]["lowering"] is None and rep["metrics"]["hips_first"] is not None
    assert rep["latency_ms"] == pytest.approx((due + 0.01 - counted.t) * 1000, abs=1)


def test_the_new_checks_measure_in_the_intended_direction():
    """A swapped pair would flip the sign (a twist would read negative and never miss its max aim)."""
    row, fly = {c.key: c.measure for c in EX["dumbbell_row"].checks}, {c.key: c.measure for c in EX["chest_fly"].checks}
    assert row["twist"] == Measure("change", ("shoulder_roll",), ("far", "start"))
    assert fly["lowering"] == Measure("time_s", moments=("start", "far"))
    assert fly["depth"] == Measure("at", ("arm_angle",), ("far",))
