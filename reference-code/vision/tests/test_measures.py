"""Each measuring word on synthetic side-view keypoints with a known answer (measures.py)."""

import math

import numpy as np
import pytest

from gymvision.checks import CheckDef, Measure
from gymvision.keypoints import KP
from gymvision.measures import (
    BAR_OFF_MARGIN,
    PREV_DESCENT_SECONDS,
    SHOULDER_DROP_RATIO,
    RepFrames,
    measure,
    measure_checks,
    moment,
)

FPS = 30.0
N = 61  # frames 0..60: 0 to 2 s
T = np.arange(N) / FPS
MOMENTS = {"start": 0.0, "far": 1.0, "end": 2.0, "rest_peak": None, "leave_far": 1.5}


def _kps(tilt=0.0, elbow=180.0):
    """N frames of a right-side profile: torso `tilt` degrees from vertical, `elbow` interior angle; each a scalar or
    a per-frame array."""
    kps = np.full((N, 26, 3), np.nan)
    tilt = np.broadcast_to(np.asarray(tilt, dtype=float), (N,))
    elbow = np.broadcast_to(np.asarray(elbow, dtype=float), (N,))
    for i in range(N):
        hip = np.array([500.0, 600.0])
        a = math.radians(tilt[i])
        shoulder = hip + 300.0 * np.array([math.sin(a), -math.cos(a)])
        el = shoulder + np.array([0.0, 150.0])
        b = math.radians(elbow[i])  # the angle at the elbow between elbow->shoulder (up) and elbow->wrist
        wrist = el + 150.0 * np.array([math.sin(b), -math.cos(b)])
        for name, p in (("hip", hip), ("shoulder", shoulder), ("elbow", el), ("wrist", wrist)):
            kps[i, KP[f"right_{name}"]] = (*p, 0.9)
    return kps


def _frames(kps, side="right", **moments):
    return RepFrames(T, kps, side, {**MOMENTS, **moments})


def _ramp(a, b, t0, t1):
    """a before t0, b after t1, linear between."""
    return np.interp(T, [t0, t1], [a, b])


def test_a_quantity_at_a_moment_is_the_median_around_it():
    elbow = _ramp(100.0, 170.0, 0.5, 1.5)
    got = measure(_frames(_kps(elbow=elbow)), Measure("at", ("elbow_angle",), ("far",)))
    assert got == pytest.approx(135.0, abs=0.5)


def test_the_max_over_a_phase():
    tilt = 5.0 + 8.0 * np.sin(np.pi * T / 2.0)  # 5 -> 13 at 1 s -> 5
    m = Measure("over", ("torso_tilt",), span=("start", "end"), take="max")
    assert measure(_frames(_kps(tilt=tilt)), m) == pytest.approx(13.0, abs=0.1)
    out = Measure("over", ("torso_tilt",), span=("far", "end"), take="min")
    # the last frame of the data is smoothed from fewer neighbours: 0.5 degrees of edge effect
    assert measure(_frames(_kps(tilt=tilt)), out) == pytest.approx(5.0, abs=0.5)


def test_change_is_the_start_value_minus_the_far_value():
    tilt = _ramp(65.0, 55.0, 0.3, 0.9)  # 10 degrees more upright by the far point
    m = Measure("change", ("torso_tilt",), ("start", "far"))
    assert measure(_frames(_kps(tilt=tilt)), m) == pytest.approx(10.0, abs=0.1)


def test_change_between_the_same_moment_is_not_measured():
    """A rep counted from the far end has t_start == t_far: its start was never seen."""
    m = Measure("change", ("torso_tilt",), ("start", "far"))
    assert measure(_frames(_kps(tilt=60.0), far=0.0), m) is None


def test_time_between_two_moments():
    m = Measure("time_s", (), ("leave_far", "end"))
    assert measure(_frames(_kps()), m) == pytest.approx(0.5)
    assert measure(_frames(_kps(), leave_far=None), m) is None
    assert measure(_frames(_kps(), leave_far=2.5), m) is None  # not positive


def test_no_torso_in_view_measures_nothing():
    kps = _kps(tilt=10.0)
    kps[:, KP["right_hip"], 2] = 0.1
    assert measure(_frames(kps), Measure("over", ("torso_tilt",), span=("start", "end"), take="max")) is None


def test_a_moment_with_no_frame_near_it_is_not_measured():
    m = Measure("at", ("elbow_angle",), ("far",))
    assert measure(_frames(_kps(), far=5.0), m) is None  # past the newest frame


def test_a_phase_that_did_not_happen_is_not_measured():
    m = Measure("over", ("torso_tilt",), span=("start", "far"), take="max")
    assert measure(_frames(_kps(tilt=10.0), far=0.0), m) is None  # out: start -> far, empty


def test_one_sided_quantities_need_the_working_side():
    m = Measure("at", ("elbow_angle",), ("far",))
    assert measure(_frames(_kps(), side=None), m) is None
    tilt = Measure("at", ("torso_tilt",), ("far",))  # both sides' torso: no side needed
    assert measure(_frames(_kps(tilt=20.0), side=None), tilt) == pytest.approx(20.0, abs=0.1)


def test_values_are_rounded_to_each_checks_digits():
    checks = (
        CheckDef("lockout", Measure("at", ("elbow_angle",), ("far",)), 0),
        CheckDef("lowering", Measure("time_s", (), ("far", "end")), 1),
        CheckDef("never", Measure("time_s", (), ("rest_peak", "end")), 1),
    )
    got = measure_checks(_frames(_kps(elbow=163.4)), checks)
    assert got == {"lockout": 163.0, "lowering": 1.0, "never": None}


def test_one_frame_spike_does_not_move_an_over_value():
    tilt = 5.0 + 8.0 * np.sin(np.pi * T / 2.0)
    spiked = tilt.copy()
    spiked[30] += 40.0
    m = Measure("over", ("torso_tilt",), span=("start", "end"), take="max")
    assert measure(_frames(_kps(tilt=spiked)), m) == pytest.approx(measure(_frames(_kps(tilt=tilt)), m), abs=1.0)


def test_the_median_over_a_phase():
    m = Measure("over", ("torso_tilt",), span=("start", "end"), take="median")
    assert measure(_frames(_kps(tilt=_ramp(10.0, 20.0, 0.0, 2.0))), m) == pytest.approx(15.0, abs=0.2)


def test_a_nan_frame_inside_an_at_window_leaves_the_median_of_the_rest():
    kps = _kps(elbow=_ramp(100.0, 170.0, 0.5, 1.5))
    kps[28] = np.nan
    got = measure(_frames(kps), Measure("at", ("elbow_angle",), ("far",)))
    assert got == pytest.approx(135.0, abs=2.5)


def test_the_left_side_is_measured_when_it_is_the_working_side():
    kps = _kps(elbow=150.0)
    for name in ("hip", "shoulder", "elbow", "wrist"):
        kps[:, KP[f"left_{name}"]] = kps[:, KP[f"right_{name}"]]
        kps[:, KP[f"right_{name}"]] = np.nan
    m = Measure("at", ("elbow_angle",), ("far",))
    assert measure(_frames(kps, side="left"), m) == pytest.approx(150.0, abs=0.1)
    assert measure(_frames(kps, side="right"), m) is None
    wrist = Measure("at", ("wrist_height",), ("far",))
    assert measure(_frames(kps, side="left"), wrist) is not None


def test_an_unknown_kind_is_refused():
    with pytest.raises(ValueError, match="unknown measure kind"):
        measure(_frames(_kps()), Measure("mean"))


def test_the_gain_over_two_moments_is_how_far_the_quantity_went_above_where_it_started():
    """Torso tilt 65 at the bar leaving the floor, tipping over to 75 before the bar is at the knee, then 40 as the
    hips extend: 10 degrees gained between the two moments, whatever comes after."""
    tilt = np.interp(T, [0.5, 0.8, 1.0, 1.5], [65.0, 75.0, 75.0, 40.0])
    m = Measure("over", ("torso_tilt",), span=("bar_off_floor", "bar_at_knee"), take="gain")
    frames = _frames(_kps(tilt=tilt), bar_off_floor=0.5, bar_at_knee=1.0)
    assert measure(frames, m) == pytest.approx(10.0, abs=0.3)
    falling = _frames(_kps(tilt=_ramp(65.0, 40.0, 0.5, 1.0)), bar_off_floor=0.5, bar_at_knee=1.0)
    assert measure(falling, m) <= 0.0


def test_a_span_with_an_unknown_moment_is_not_measured():
    m = Measure("over", ("torso_tilt",), span=("bar_off_floor", "bar_at_knee"), take="gain")
    assert measure(_frames(_kps(tilt=60.0), bar_off_floor=0.5, bar_at_knee=None), m) is None


BAR_FPS = 30.0
BAR_T = np.arange(int(4.0 * BAR_FPS)) / BAR_FPS  # 0 to 4 s; t_start at 3 s, as the floor is looked for before it
FLOOR_Y, KNEE_Y, TORSO_PX = 1000.0, 800.0, 300.0


def _bar_frames(wrist_y, wrist_conf=0.9):
    """A right-side profile: hip at y 600, shoulder at 300 (a 300 px torso), knee at 800, wrist at `wrist_y` per
    frame; t_start 3.0 s, t_far 3.8 s."""
    n = len(BAR_T)
    kps = np.full((n, 26, 3), np.nan)
    for name, (x, y) in {"shoulder": (500.0, 300.0), "hip": (500.0, 600.0), "knee": (560.0, KNEE_Y)}.items():
        kps[:, KP[f"right_{name}"]] = (x, y, 0.9)
    kps[:, KP["right_wrist"], 0] = 540.0
    kps[:, KP["right_wrist"], 1] = wrist_y
    kps[:, KP["right_wrist"], 2] = wrist_conf
    return RepFrames(BAR_T, kps, "right", {"start": 3.0, "far": 3.8, "end": 4.0, "rest_peak": None, "leave_far": None})


def test_the_bar_leaves_the_floor_and_reaches_the_knee():
    """The wrist sits at the floor until 1.5 s, then rises 300 px a second: it is past the floor margin (15 px) after
    0.05 s and at the knee (200 px up) at 2.167 s."""
    wrist_y = np.where(BAR_T < 1.5, FLOOR_Y, FLOOR_Y - 300.0 * (BAR_T - 1.5))
    frames = _bar_frames(wrist_y)
    assert BAR_OFF_MARGIN * TORSO_PX == pytest.approx(15.0)
    assert moment(frames, "bar_off_floor") == pytest.approx(1.5, abs=2 / BAR_FPS)
    assert moment(frames, "bar_at_knee") == pytest.approx(1.5 + 200.0 / 300.0, abs=1.01 / BAR_FPS)


def test_the_bar_moments_need_the_wrist_and_the_knee():
    rising = np.where(BAR_T < 1.5, FLOOR_Y, FLOOR_Y - 300.0 * (BAR_T - 1.5))
    unseen = _bar_frames(rising, wrist_conf=0.1)
    assert moment(unseen, "bar_off_floor") is None and moment(unseen, "bar_at_knee") is None
    short = _bar_frames(np.where(BAR_T < 1.5, FLOOR_Y, np.maximum(FLOOR_Y - 300.0 * (BAR_T - 1.5), 850.0)))
    assert moment(short, "bar_off_floor") is not None
    assert moment(short, "bar_at_knee") is None  # never as high as the knee
    no_side = RepFrames(BAR_T, _bar_frames(rising).kps, None, _bar_frames(rising).moments)
    assert moment(no_side, "bar_off_floor") is None


def test_the_floor_needs_a_few_frames_before_the_start():
    rising = np.where(BAR_T < 1.5, FLOOR_Y, FLOOR_Y - 300.0 * (BAR_T - 1.5))
    frames = _bar_frames(rising)
    late = RepFrames(frames.t, frames.kps, "right", {**frames.moments, "start": BAR_T[3]})  # 4 frames up to it
    assert moment(late, "bar_off_floor") is None


def test_moments_given_by_the_caller_win():
    rising = np.where(BAR_T < 1.5, FLOOR_Y, FLOOR_Y - 300.0 * (BAR_T - 1.5))
    frames = _bar_frames(rising)
    given = RepFrames(frames.t, frames.kps, "right", {**frames.moments, "bar_off_floor": 0.7})
    assert moment(given, "bar_off_floor") == 0.7
    assert moment(given, "start") == 3.0


def test_the_floor_is_looked_for_only_after_the_previous_pull():
    """Lower frames before prev_end + PREV_DESCENT_SECONDS (the previous pull, or anything before it) are not the
    floor this pull starts from: here the wrist sits 100 px lower until 1.0 s, at the floor until 1.5 s, then rises."""
    wrist_y = np.where(BAR_T < 1.0, FLOOR_Y + 100.0, np.where(BAR_T < 1.5, FLOOR_Y, FLOOR_Y - 300.0 * (BAR_T - 1.5)))
    frames = _bar_frames(wrist_y)
    assert moment(frames, "bar_off_floor") == pytest.approx(1.0, abs=2 / BAR_FPS)  # the lower level taken for floor
    after = RepFrames(frames.t, frames.kps, "right", {**frames.moments, "prev_end": 1.0 - PREV_DESCENT_SECONDS})
    assert moment(after, "bar_off_floor") == pytest.approx(1.5, abs=2 / BAR_FPS)


def _landing_frames(wrist_y, end=2.8):
    """_bar_frames with the rep's end at `end` and its start at 1.0 s (the floor window before it: 0 to 1 s)."""
    frames = _bar_frames(wrist_y)
    return RepFrames(frames.t, frames.kps, "right", {**frames.moments, "start": 1.0, "far": 2.0, "end": end})


# the wrist at the floor until 0.8 s, up 300 px by 1.6 s, held to 2.2 s, back down at 300 px a second by 3.2 s
LIFT_AND_LOWER = np.interp(BAR_T, [0.0, 0.8, 1.6, 2.2, 3.2, 4.0], [FLOOR_Y, FLOOR_Y, 700.0, 700.0, FLOOR_Y, FLOOR_Y])


def test_the_bar_is_back_on_the_floor_when_the_wrist_is_back_within_the_margin_of_it():
    """After the rep's end (2.8 s, on the way down) the wrist is within the floor margin (15 px) from 3.15 s."""
    assert moment(_landing_frames(LIFT_AND_LOWER), "bar_on_floor") == pytest.approx(3.15, abs=2 / BAR_FPS)


def test_the_landing_is_unknown_until_it_is_seen():
    unseen = _landing_frames(LIFT_AND_LOWER)
    unseen.kps[BAR_T > 2.8, KP["right_wrist"], 2] = 0.1
    assert moment(unseen, "bar_on_floor") is None
    hanging = _landing_frames(np.where(BAR_T > 2.8, np.minimum(LIFT_AND_LOWER, FLOOR_Y - 60.0), LIFT_AND_LOWER))
    # held 0.2 torso lengths up after the end
    assert moment(hanging, "bar_on_floor") is None
    full, seen = _landing_frames(LIFT_AND_LOWER), BAR_T <= 3.0
    cut = RepFrames(full.t[seen], full.kps[seen], "right", full.moments)
    assert moment(cut, "bar_on_floor") is None  # still coming down in the newest frame


def _shoulders(roll_deg, conf=0.9, torso=300.0):
    """N frames of a bent-over lifter seen from the side, working side left: the left shoulder sits
    SHOULDER_DROP_RATIO * torso * sin(roll) above the right one; both hips `torso` px behind."""
    roll = np.broadcast_to(np.radians(np.asarray(roll_deg, dtype=float)), (N,))
    kps = np.full((N, 26, 3), np.nan)
    for i in range(N):
        right_sh = np.array([400.0, 500.0])
        left_sh = right_sh + np.array([0.0, -SHOULDER_DROP_RATIO * torso * math.sin(roll[i])])
        for side, sh in (("left", left_sh), ("right", right_sh)):
            kps[i, KP[f"{side}_shoulder"]] = (*sh, conf)
            kps[i, KP[f"{side}_hip"]] = (sh[0] + torso, sh[1], 0.9)
    return kps


def test_shoulder_roll_reads_the_working_shoulder_raised_above_the_other():
    m = Measure("at", ("shoulder_roll",), ("far",))
    assert measure(_frames(_shoulders(0.0), side="left"), m) == pytest.approx(0.0, abs=0.1)
    assert measure(_frames(_shoulders(30.0), side="left"), m) == pytest.approx(30.0, abs=0.5)
    assert measure(_frames(_shoulders(30.0), side="right"), m) == pytest.approx(-30.0, abs=0.5)  # the other side up


def test_twist_is_the_roll_at_the_far_point_minus_at_the_start():
    m = Measure("change", ("shoulder_roll",), ("far", "start"))
    assert measure(_frames(_shoulders(_ramp(5.0, 35.0, 0.3, 0.9)), side="left"), m) == pytest.approx(30.0, abs=0.5)


def test_shoulder_roll_needs_both_shoulders_and_the_working_side():
    m = Measure("at", ("shoulder_roll",), ("far",))
    assert measure(_frames(_shoulders(20.0, conf=0.1), side="left"), m) is None
    assert measure(_frames(_shoulders(20.0), side=None), m) is None


def _arm(elev_deg, toward_camera_deg=0.0, length=240.0):
    """N frames of a right arm from a shoulder at (500, 400): `elev_deg` above the horizontal (90 straight up), swung
    `toward_camera_deg` out of the image plane (which shortens only its horizontal part in the image)."""
    elev = np.broadcast_to(np.radians(np.asarray(elev_deg, dtype=float)), (N,))
    swing = np.broadcast_to(np.radians(np.asarray(toward_camera_deg, dtype=float)), (N,))
    kps = np.full((N, 26, 3), np.nan)
    for i in range(N):
        sh = np.array([500.0, 400.0])
        wrist = sh + length * np.array([math.cos(elev[i]) * math.cos(swing[i]), -math.sin(elev[i])])
        kps[i, KP["right_shoulder"]] = (*sh, 0.9)
        kps[i, KP["right_wrist"]] = (*wrist, 0.9)
    return kps


def test_arm_angle_is_measured_from_straight_up():
    elev = _ramp(90.0, -10.0, 0.2, 1.0)  # straight up at the start, 10 degrees below level at the far point
    assert measure(_frames(_arm(elev)), Measure("at", ("arm_angle",), ("far",))) == pytest.approx(100.0, abs=0.5)
    assert measure(_frames(_arm(elev)), Measure("at", ("arm_angle",), ("start",))) == pytest.approx(0.0, abs=0.5)


def test_arm_angle_does_not_depend_on_the_arm_swinging_toward_the_camera():
    elev = _ramp(90.0, 0.0, 0.2, 1.0)
    got = measure(_frames(_arm(elev, toward_camera_deg=70.0)), Measure("at", ("arm_angle",), ("far",)))
    assert got == pytest.approx(90.0, abs=0.5)


def test_arm_angle_without_an_arm_in_view_is_not_measured():
    kps = _arm(0.0)
    kps[:, KP["right_wrist"], 2] = 0.1
    assert measure(_frames(kps), Measure("at", ("arm_angle",), ("far",))) is None
    assert measure(_frames(_arm(0.0), side=None), Measure("at", ("arm_angle",), ("far",))) is None
