from dataclasses import replace

import numpy as np
import pytest

from gymvision.counter import CounterConfig, RepCounter

from synthetic import rep_profile

HIGH = CounterConfig(rest_threshold=160, far_threshold=120, full_rom_threshold=95, min_rep_seconds=0.4)


def feed(config, t, values):
    counter = RepCounter(config)
    for ti, v in zip(t, values):
        counter.update(float(ti), float(v))
    return counter


def run(config, t, values):
    return feed(config, t, values).reps


def test_counts_full_cycles():
    t, v = rep_profile(3, rest=175, far=80)
    reps = run(HIGH, t, v)
    assert [r.index for r in reps] == [1, 2, 3]
    assert not any(r.partial for r in reps)


def test_rep_timing_and_extreme():
    t, v = rep_profile(1, rest=175, far=80, rep_seconds=2.0, hold_seconds=1.0)
    (rep,) = run(HIGH, t, v)
    assert rep.extreme == pytest.approx(80, abs=0.5)
    assert rep.t_far == pytest.approx(2.0, abs=0.05)
    assert rep.t_start < rep.t_far < rep.t_end


def test_shallow_dips_are_not_reps():
    t, v = rep_profile(3, rest=175, far=130)
    assert run(HIGH, t, v) == []


def test_jitter_at_the_far_threshold_counts_once():
    v = [170.0] * 10 + [119.0, 121.0] * 10 + [170.0] * 10
    t = np.arange(len(v)) / 30.0
    assert len(run(HIGH, t, v)) == 1


def test_partial_rep_is_flagged():
    t, v = rep_profile(1, rest=175, far=110)
    (rep,) = run(HIGH, t, v)
    assert rep.partial


def test_too_fast_cycle_is_rejected():
    t, v = rep_profile(1, rest=175, far=80, rep_seconds=0.2)
    assert run(HIGH, t, v) == []


def test_rejections_are_recorded_with_a_reason():
    t, v = rep_profile(1, rest=175, far=80, rep_seconds=0.2)
    (rejected,) = feed(HIGH, t, v).rejected
    assert "too short" in rejected.reason and rejected.code == "too_short"
    assert rejected.t_start < rejected.t_end


def test_a_cycle_that_starts_at_the_far_end_is_rejected_with_its_code():
    v = np.concatenate([np.full(30, 80.0), np.linspace(80, 175, 30), np.full(30, 175.0)])
    (rejected,) = feed(HIGH, np.arange(len(v)) / 30.0, v).rejected
    assert rejected.reason == "started at the far end" and rejected.code == "started_far"


PHASED = CounterConfig(rest_threshold=160, far_threshold=120, full_rom_threshold=95, min_phase_seconds=0.45)


def test_too_fast_phase_is_rejected():
    # drop to the bottom in 0.1 s, come back up over 1.5 s
    v = np.concatenate([np.full(30, 175.0), np.linspace(175, 80, 4), np.linspace(80, 175, 45), np.full(30, 175.0)])
    t = np.arange(len(v)) / 30.0
    counter = feed(PHASED, t, v)
    assert counter.reps == []
    assert "phase" in counter.rejected[0].reason and counter.rejected[0].code == "short_phase"


def test_normal_reps_pass_the_phase_check():
    t, v = rep_profile(3, rest=175, far=80)
    assert len(run(PHASED, t, v)) == 3


def test_too_long_cycle_is_rejected():
    cfg = CounterConfig(rest_threshold=160, far_threshold=120, full_rom_threshold=95, max_rep_seconds=8.0)
    t, v = rep_profile(1, rest=175, far=80, rep_seconds=14.0)
    counter = feed(cfg, t, v)
    assert counter.reps == []
    assert "too long" in counter.rejected[0].reason and counter.rejected[0].code == "too_long"


def test_start_at_far_not_counted_by_default():
    t, v = rep_profile(2, rest=175, far=80, start_at_far=True)
    assert len(run(HIGH, t, v)) == 2


def test_start_at_far_counted_when_configured():
    cfg = CounterConfig(rest_threshold=160, far_threshold=120, full_rom_threshold=95, count_first_from_far=True)
    t, v = rep_profile(2, rest=175, far=80, start_at_far=True)
    assert len(run(cfg, t, v)) == 3


def test_low_rest_side():
    cfg = CounterConfig(rest_threshold=110, far_threshold=150, full_rom_threshold=165, rest_side="low")
    t, v = rep_profile(3, rest=90, far=178)
    reps = run(cfg, t, v)
    assert len(reps) == 3
    assert reps[0].extreme == pytest.approx(178, abs=0.5)
    assert not reps[0].partial


def test_low_rest_side_partial():
    cfg = CounterConfig(rest_threshold=110, far_threshold=150, full_rom_threshold=165, rest_side="low")
    t, v = rep_profile(1, rest=90, far=158)
    (rep,) = run(cfg, t, v)
    assert rep.partial


def test_nan_values_are_ignored():
    t, v = rep_profile(1, rest=175, far=80)
    v = v.copy()
    v[40:45] = np.nan
    assert len(run(HIGH, t, v)) == 1


def test_update_returns_each_new_rep():
    counter = RepCounter(HIGH)
    t, v = rep_profile(2, rest=175, far=80)
    returned = [r for ti, vi in zip(t, v) if (r := counter.update(float(ti), float(vi))) is not None]
    assert returned == counter.reps


@pytest.mark.parametrize(
    "kwargs",
    [
        dict(rest_threshold=120, far_threshold=160, full_rom_threshold=95),
        dict(rest_threshold=160, far_threshold=120, full_rom_threshold=130),
        dict(rest_threshold=110, far_threshold=150, full_rom_threshold=140, rest_side="low"),
        dict(rest_threshold=160, far_threshold=120, full_rom_threshold=95, min_rep_seconds=-1),
        dict(rest_threshold=160, far_threshold=120, full_rom_threshold=95, rest_side="sideways"),
        dict(rest_threshold=160, far_threshold=120, full_rom_threshold=95, min_phase_seconds=-0.1),
        dict(rest_threshold=160, far_threshold=120, full_rom_threshold=95, max_rep_seconds=0.3),
        dict(rest_threshold=160, far_threshold=120, full_rom_threshold=95, max_rest_gap_seconds=0),
        dict(rest_threshold=160, far_threshold=120, full_rom_threshold=95, max_return_gap_seconds=0),
    ],
)
def test_invalid_config_is_rejected(kwargs):
    with pytest.raises(ValueError):
        CounterConfig(**kwargs)


SQUAT_LIKE = CounterConfig(
    rest_threshold=155,
    far_threshold=120,
    full_rom_threshold=95,
    min_rep_seconds=0.6,
    min_phase_seconds=0.35,
    max_rep_seconds=8.0,
)


def test_undetected_descent_does_not_shorten_the_rep():
    # 3 squats (2 s reps, 1 s holds at 30 fps); rep 2's descent (frames 122-147) is not detected
    t, v = rep_profile(3, rest=175, far=80)
    v = v.copy()
    v[122:148] = np.nan
    counter = feed(SQUAT_LIKE, t, v)
    assert counter.rejected == []
    assert len(counter.reps) == 3
    assert counter.reps[1].t_start <= t[122]


def test_rep_starts_at_the_last_moment_at_rest():
    t, v = rep_profile(1, rest=175, far=80)
    (rep,) = run(HIGH, t, v)
    last_rest = t[(v >= 160) & (t < rep.t_far)][-1]
    assert rep.t_start == last_rest


PRESS_LIKE = CounterConfig(
    rest_threshold=0.9,
    far_threshold=0.35,
    full_rom_threshold=0.2,
    min_rep_seconds=0.5,
    count_first_from_far=True,
    max_rep_seconds=8.0,
)


def _arms_down_then(seconds: float, *rest: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    v = np.concatenate([np.full(int(seconds * 30), -1.0), *rest])
    return np.arange(len(v)) / 30.0, v


def test_press_from_the_rack_after_a_long_wait_is_counted():
    # 10 s with the arms down, bring the bar to the rack, then 5 presses (the first from the rack)
    _, presses = rep_profile(4, rest=1.2, far=0.05, start_at_far=True)
    t, v = _arms_down_then(10.0, np.linspace(-1.0, 0.05, 30), presses)
    counter = feed(PRESS_LIKE, t, v)
    assert len(counter.reps) == 5, counter.rejected
    first = counter.reps[0]
    assert first.t_end - first.t_start < 2.0  # the rise, not the wait


def test_swinging_the_arms_overhead_is_not_a_rep():
    # arms down, a 0.2 s swing straight overhead, then 5 presses (overhead -> rack -> overhead)
    _, presses = rep_profile(5, rest=1.2, far=0.05)
    t, v = _arms_down_then(3.0, np.linspace(-1.0, 1.2, 6), presses)
    counter = feed(PRESS_LIKE, t, v)
    assert len(counter.reps) == 5
    assert "too short" in counter.rejected[0].reason


def _from_the_rack(rise_frames: int) -> tuple[np.ndarray, np.ndarray]:
    """Hold at the rack (far) for 1 s, rise linearly to overhead in rise_frames, hold overhead."""
    v = np.concatenate([np.full(30, 0.05), np.linspace(0.05, 1.2, rise_frames), np.full(30, 1.2)])
    return np.arange(len(v)) / 30.0, v


def test_a_rep_from_far_is_a_half_cycle_and_checked_against_half_min_rep_seconds():
    # 12-frame rise: from the last sample at the rack to the first at rest takes 0.30 s, inside
    # min_rep_seconds (0.5 s, a full cycle) but past half of it
    t, v = _from_the_rack(12)
    counter = feed(PRESS_LIKE, t, v)
    assert len(counter.reps) == 1, counter.rejected
    assert counter.reps[0].t_end - counter.reps[0].t_start == pytest.approx(0.30, abs=1e-9)


def test_a_rep_from_far_faster_than_half_min_rep_seconds_is_rejected():
    t, v = _from_the_rack(8)  # 0.20 s from the rack to rest
    counter = feed(PRESS_LIKE, t, v)
    assert counter.reps == []
    assert "too short (0.20s)" in counter.rejected[0].reason


def _squats_with_a_long_gap(gap_seconds: float, hidden_descent_frames: int) -> tuple[np.ndarray, np.ndarray]:
    """3 squats; before rep 2 the lifter stands undetected for gap_seconds and is detected again
    hidden_descent_frames into rep 2's descent (2 s reps, 1 s holds, 30 fps)."""
    t, v = rep_profile(3, rest=175, far=80)
    gap = int(round(gap_seconds * 30))
    v = np.concatenate([v[:120], np.full(gap, 175.0), v[120:]])
    v[120 : 120 + gap + hidden_descent_frames] = np.nan
    return np.arange(len(v)) / 30.0, v


def test_a_long_undetected_wait_at_rest_does_not_lengthen_the_next_rep():
    t, v = _squats_with_a_long_gap(11.4, hidden_descent_frames=12)  # seen again partway down
    counter = feed(SQUAT_LIKE, t, v)
    assert counter.rejected == []
    assert len(counter.reps) == 3
    first_seen = t[~np.isnan(v) & (t > t[119])][0]
    assert counter.reps[1].t_start == first_seen


def test_a_long_undetected_wait_then_seen_at_the_bottom_still_counts():
    # the whole descent is hidden: there is no descent to judge with min_phase_seconds
    t, v = _squats_with_a_long_gap(5.0, hidden_descent_frames=28)
    counter = feed(SQUAT_LIKE, t, v)
    assert counter.rejected == []
    assert len(counter.reps) == 3


def _arms_down_rack_press(rack: float, hold_seconds: float = 1.0) -> tuple[np.ndarray, np.ndarray]:
    """Arms down for 3 s, bring the bar to the rack, hold, press to overhead (one rep from far)."""
    return _arms_down_then(
        3.0,
        np.linspace(-1.0, rack, 30),
        np.full(int(hold_seconds * 30), rack),
        np.linspace(rack, 1.2, 30),
        np.full(30, 1.2),
    )


def test_a_rep_from_far_reports_the_extreme_of_its_final_rise():
    t, v = _arms_down_rack_press(rack=0.05)
    (rep,) = feed(PRESS_LIKE, t, v).reps
    assert rep.extreme == pytest.approx(0.05)  # the rack, not the arms hanging at -1.0
    assert rep.t_start <= rep.t_far < rep.t_end
    assert rep.t_far >= 4.0  # after the bar reached the rack
    assert not rep.partial


def test_a_rep_from_far_starting_short_of_full_range_is_partial():
    # rack between full_rom_threshold (0.2) and far_threshold (0.35): the press did not start from
    # full depth, although the arms hung far below it earlier
    t, v = _arms_down_rack_press(rack=0.27)
    (rep,) = feed(PRESS_LIKE, t, v).reps
    assert rep.extreme == pytest.approx(0.27)
    assert rep.partial


def test_the_rise_bottom_lies_at_or_beyond_full_range():
    with pytest.raises(ValueError, match="rise_bottom_threshold"):
        CounterConfig(rest_threshold=0.75, far_threshold=0.4, full_rom_threshold=0.25, rise_bottom_threshold=0.3)


DEADLIFT_LIKE = CounterConfig(
    rest_side="low",
    rest_threshold=115,
    far_threshold=150,
    full_rom_threshold=160,
    min_rep_seconds=0.6,
    min_phase_seconds=0.35,
    max_rep_seconds=8.0,
)


def test_a_return_to_rest_that_was_not_seen_is_not_a_rep():
    # Real failure (golden deadlift-03): someone walks into the frame. Its first two (degenerate)
    # frames read as rest, then standing reads as the far end; the lifter is lost for 4.5 s and seen
    # again bent over the bar (rest). Then 3 real deadlifts. The phantom cycle is shorter than
    # max_rep_seconds and its phases are slow, but its return to rest was never seen.
    walk_in = np.concatenate(
        [
            np.full(180, np.nan),  # nobody in frame
            [16.0, 11.0],  # entering at the frame edge: a degenerate hip angle
            np.linspace(160.0, 178.0, 24),
            np.full(24, 178.0),
            np.linspace(178.0, 150.0, 10),  # walking, standing
            np.full(135, np.nan),  # lost for 4.5 s
            np.full(30, 107.0),  # seen again, bent over the bar
        ]
    )
    _, lifts = rep_profile(3, rest=90, far=178)
    v = np.concatenate([walk_in, lifts])
    t = np.arange(len(v)) / 30.0
    counter = feed(DEADLIFT_LIKE, t, v)
    assert len(counter.reps) == 3, counter.rejected
    assert counter.reps[0].t_start > t[len(walk_in)]
    (rejected,) = counter.rejected
    assert "not seen" in rejected.reason and rejected.code == "return_not_seen"


def test_a_briefly_hidden_return_still_counts():
    # 3 deadlifts (2 s reps, 1 s holds, 30 fps); 0.9 s of rep 2's lowering (lockout at frame 150) is not detected
    t, v = rep_profile(3, rest=90, far=178)
    v = v.copy()
    v[151:178] = np.nan
    counter = feed(DEADLIFT_LIKE, t, v)
    assert counter.rejected == []
    assert len(counter.reps) == 3


def test_a_dropout_during_a_lockout_hold_does_not_hide_the_return():
    # 3 deadlifts (2 s reps, 1 s holds, 30 fps); rep 2 pauses 2 s at lockout (frame 150) and the lifter
    # is undetected for 1.5 s of that pause. The lowering afterwards is fully seen, so the return was seen.
    t, v = rep_profile(3, rest=90, far=178)
    v = np.concatenate([v[:150], np.full(60, 178.0), v[150:]])
    v[158:203] = np.nan
    t = np.arange(len(v)) / 30.0
    counter = feed(DEADLIFT_LIKE, t, v)
    assert counter.rejected == []
    assert len(counter.reps) == 3


def _rise_from_bottom(rise_frames: int, hidden_before: bool) -> tuple[np.ndarray, np.ndarray]:
    """A squat rise from the bottom (80) to standing (175) over rise_frames + 1 samples at 30 fps.

    hidden_before: the lifter stands for 1 s, then is undetected for 3 s (longer than max_rest_gap_seconds)
    and is seen again at the bottom: the descent was hidden. Otherwise the signal holds at the bottom
    for 1 s first: a rep from far.
    """
    rise = np.linspace(80.0, 175.0, rise_frames + 1)
    before = np.concatenate([np.full(30, 175.0), np.full(90, np.nan)]) if hidden_before else np.full(30, 80.0)
    v = np.concatenate([before, rise, np.full(30, 175.0)])
    return np.arange(len(v)) / 30.0, v


FROM_FAR_SQUAT_LIKE = replace(SQUAT_LIKE, count_first_from_far=True)


@pytest.mark.parametrize("hidden_before", [True, False], ids=["descent-hidden", "from-far"])
def test_a_half_seen_rep_is_checked_against_half_min_rep_seconds(hidden_before):
    # The same rise is the only part of the rep that was seen either way: from the bottom to the first
    # sample at rest (155) takes 0.43 s, inside min_rep_seconds (0.6 s, a full cycle) but past half of it.
    t, v = _rise_from_bottom(16, hidden_before)
    counter = feed(FROM_FAR_SQUAT_LIKE, t, v)
    assert len(counter.reps) == 1, counter.rejected
    rep = counter.reps[0]
    assert rep.t_end - rep.t_start == pytest.approx(13 / 30, abs=1e-9)


@pytest.mark.parametrize("hidden_before", [True, False], ids=["descent-hidden", "from-far"])
def test_a_half_seen_rep_faster_than_half_min_rep_seconds_is_rejected(hidden_before):
    t, v = _rise_from_bottom(8, hidden_before)  # 0.23 s from the bottom to rest
    counter = feed(FROM_FAR_SQUAT_LIKE, t, v)
    assert counter.reps == []
    assert "too short" in counter.rejected[0].reason
