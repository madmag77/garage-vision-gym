"""gymvision.lab and `gymvision lab-report`: the analysis on synthetic signals, no GPU (pose is never run here)."""

import dataclasses
import json

import numpy as np
import pytest

from gymvision.cli import main
from gymvision.counter import CounterConfig
from gymvision.exercises import load_exercises
from gymvision.keypoints import N_KEYPOINTS, KeypointSequence
from gymvision.lab import (
    TILT,
    SignalReport,
    Suggestion,
    analyze_keypoints,
    analyze_signal,
    format_report,
    lab_keypoints,
    suggest,
    suggestions,
    turning_points,
)
from gymvision.pipeline import count_reps
from gymvision.signals import SIDES, SIGNALS

from synthetic import rep_profile, sequence_for_signal


def kinds(turns):
    return [turn.kind for turn in turns]


def test_turning_points_alternate_and_ignore_jitter_under_the_swing():
    t = np.arange(12, dtype=float)
    x = np.array([170, 168, 171, 120, 60, 64, 58, 100, 172, 169, 171, 170], dtype=float)
    turns = turning_points(t, x, min_swing=20)
    assert kinds(turns) == ["peak", "valley", "peak"]
    assert [turn.value for turn in turns] == [171, 58, 172]  # jitter (168, 64, 169) makes no turn
    assert [turn.t for turn in turns] == [2, 6, 8]
    assert turning_points(t, x, min_swing=200) == []


def test_turning_points_skip_nan_and_count_a_last_extreme_the_recording_ends_on():
    t = np.arange(7, dtype=float)
    x = np.array([np.nan, 90, 95, np.nan, 170, 165, 175], dtype=float)  # a deadlift-like rise, still rising at the end
    turns = turning_points(t, x, min_swing=30)
    assert kinds(turns) == ["valley", "peak"] and turns[0].value == 90 and turns[-1].value == 175
    assert turning_points(t, np.full(7, np.nan), 10) == []


def test_a_squat_like_signal_gives_its_cycles_range_and_working_thresholds():
    t, knee = rep_profile(5, rest=172, far=60)
    seq = sequence_for_signal("knee_angle", t, knee, side="right")
    reports = analyze_keypoints(seq)
    assert [(r.signal, r.side) for r in reports] == [(s, side) for s in SIGNALS for side in SIDES] + [(TILT, "both")]
    knee_right = next(r for r in reports if (r.signal, r.side) == ("knee_angle", "right"))
    assert knee_right.coverage == 1.0 and knee_right.cycles == 5
    assert knee_right.lo == pytest.approx(60, abs=3) and knee_right.hi == pytest.approx(172, abs=1)
    assert len(knee_right.values("valley")) == 5 and all(abs(v - 60) < 3 for v in knee_right.values("valley"))
    others = [r for r in reports if (r.signal, r.side) != ("knee_angle", "right")]
    assert all(r.coverage == 0.0 and r.cycles == 0 for r in others)  # the synthetic limb's other joints are unsure

    s = suggest(reports)
    assert (s.signal, s.side, s.rest_side) == ("knee_angle", "right", "high")
    assert 172 > s.rest_threshold > s.far_threshold > s.full_rom_threshold > 60
    # the suggested thresholds count every recorded rep as full
    squat = load_exercises()["squat"]
    counter = CounterConfig(s.rest_threshold, s.far_threshold, s.full_rom_threshold, rest_side=s.rest_side)
    result = count_reps(seq, dataclasses.replace(squat, counter=counter, max_bar_drift=None))
    assert (result.count, result.partial_count) == (5, 0)


def test_a_signal_resting_low_like_a_deadlift_gets_rest_side_low():
    t, hip = rep_profile(4, rest=80, far=170)  # rest at the bottom: the first turn is a valley
    seq = sequence_for_signal("hip_angle", t, hip)
    s = suggest(analyze_keypoints(seq))
    assert (s.signal, s.side, s.rest_side) == ("hip_angle", "left", "low")
    assert 80 < s.rest_threshold < s.far_threshold < s.full_rom_threshold < 170
    deadlift = load_exercises()["deadlift"]
    counter = CounterConfig(s.rest_threshold, s.far_threshold, s.full_rom_threshold, rest_side="low")
    result = count_reps(seq, dataclasses.replace(deadlift, counter=counter, max_bar_drift=None))
    assert (result.count, result.partial_count) == (4, 0)


def test_wrist_height_thresholds_keep_two_decimals():
    t, wrist = rep_profile(3, rest=-0.6, far=1.1)  # a press: hands at the shoulders... here below, then overhead
    s = suggest(analyze_keypoints(sequence_for_signal("wrist_height", t, wrist)))
    assert (s.signal, s.rest_side) == ("wrist_height", "low")
    assert s.rest_threshold != round(s.rest_threshold) and round(s.rest_threshold, 2) == s.rest_threshold
    assert "rest_side: low" in s.yaml() and "signal: wrist_height" in s.yaml()


def test_the_signal_that_moves_most_is_suggested_and_jitter_alone_is_not():
    t = np.arange(300) / 30.0
    small = 170 + 4 * np.sin(2 * np.pi * t)  # 8 degrees of wobble: under MIN_SWING
    assert analyze_signal(t, small, "knee_angle", "left").cycles == 0
    big = analyze_signal(t, 120 + 50 * np.sin(2 * np.pi * t / 2), "elbow_angle", "left")
    mid = analyze_signal(t, 150 + 20 * np.sin(2 * np.pi * t / 2), "hip_angle", "left")
    assert big.cycles >= 4
    assert suggest([mid, big]).signal == "elbow_angle"
    assert suggest([analyze_signal(t, small, "knee_angle", "left")]) is None


def _zigzag(points: list[float], signal: str, side: str) -> SignalReport:
    t = np.arange(len(points) * 30) / 30.0
    x = np.interp(t, np.linspace(0, t[-1], len(points)), points)
    return analyze_signal(t, x, signal, side, smoothing=None)


def test_one_odd_cycle_neither_hides_a_signal_nor_spoils_its_thresholds():
    """Recorded: bench: one cycle of the right elbow peaked at 145 deg while another bottomed at 141, so its plain
    min/max ends overlapped and the report suggested nothing at all, not even the wrist height that counts the reps."""
    # each rest value twice: the lifter waits at rest between reps
    elbow = _zigzag([165, 165, 70, 145, 145, 80, 170, 170, 141, 168, 168, 75, 172, 172, 72, 166, 166], "elbow_angle",
                    "right")  # fmt: skip
    wrist = _zigzag([0.95, 0.95, 0.26, 0.95, 0.95, 0.27, 0.94, 0.94, 0.55, 0.95, 0.95, 0.25, 0.96, 0.96, 0.26, 0.95,
                     0.95], "wrist_height", "left")  # fmt: skip
    found = suggestions([elbow, wrist])
    assert {s.signal for s in found} == {"elbow_angle", "wrist_height"}
    w = next(s for s in found if s.signal == "wrist_height")
    assert (w.rest_side, w.cycles) == ("high", 5)
    assert 0.95 > w.rest_threshold > w.far_threshold > w.full_rom_threshold > 0.27
    assert (w.shallow, w.unrested) == (1, 0)  # the odd cycle is reported, not built into the thresholds
    assert suggest([elbow, wrist]) == found[0]
    assert next(s for s in found if s.signal == "elbow_angle").rest_side == "high"


def test_rest_is_where_the_signal_waits_even_when_the_recording_starts_mid_rep():
    t, knee = rep_profile(4, rest=172, far=60)
    start = int(np.argmin(knee[: len(knee) // 3]))  # cut at the bottom of the first squat: the first turn is a valley
    report = analyze_signal(t[start:], knee[start:], "knee_angle", "left", smoothing=None)
    assert report.turns[0].kind == "valley" and suggest([report]).rest_side == "high"  # the first turn would say low
    t, hip = rep_profile(4, rest=80, far=170)  # a deadlift's hips: rest low
    report = analyze_signal(t[45:], hip[45:], "hip_angle", "left", smoothing=None)
    assert suggest([report]).rest_side == "low"


def test_torso_tilt_is_reported_but_never_suggested_as_a_counter_signal():
    t = np.arange(300) / 30.0
    tilt = analyze_signal(t, 40 + 35 * np.sin(2 * np.pi * t / 2), TILT, "both")
    assert tilt.cycles >= 4 and suggest([tilt]) is None


def test_a_sparsely_seen_signal_is_not_suggested():
    t, knee = rep_profile(5, rest=172, far=60)
    knee = knee.copy()
    knee[::3] = np.nan
    knee[1::3] = np.nan  # seen in a third of the frames
    report = analyze_signal(t, knee, "knee_angle", "left", smoothing=None)
    assert report.coverage == pytest.approx(1 / 3, abs=0.01) and report.cycles == 5
    assert suggest([report]) is None


def test_the_report_lists_every_signal_and_the_yaml_only_for_the_side_camera():
    t, knee = rep_profile(3, rest=172, far=60)
    reports = analyze_keypoints(sequence_for_signal("knee_angle", t, knee))
    s = suggest(reports)
    side = format_report("side", reports, s)
    assert side.startswith("== side camera ==")
    assert all(name in side for name in (*SIGNALS, TILT))
    assert "moves most: knee_angle (left side)" in side and "counter: {rest_side: high" in side
    assert "1. knee_angle (left side): 3 cycles, 0 shallow, 0 not back to rest" in side
    front = format_report("front", reports, s)
    assert "moves most" in front and "counter:" not in front
    empty = SignalReport("knee_angle", "left", 0.0, *([float("nan")] * 4), ())
    assert "no counter signal moves" in format_report("side", [empty], None)


def test_suggestion_yaml_parses_into_a_counter_config():
    import yaml

    s = Suggestion("knee_angle", "left", "high", 155.0, 113.0, 71.0)
    data = yaml.safe_load(s.yaml())
    assert data == {"signal": "knee_angle",
                    "counter": {"rest_side": "high", "rest_threshold": 155, "far_threshold": 113,
                                "full_rom_threshold": 71}}  # fmt: skip
    CounterConfig(**data["counter"])


class FakeEstimator:
    """Two people per frame: the lifter at the spot and a bystander at the edge (MainPersonTracker picks the lifter)."""

    def __call__(self, image):
        h, w = image.shape[:2]
        lifter = np.tile([w * 0.5, h * 0.7], (N_KEYPOINTS, 1)) + np.linspace(0, 30, N_KEYPOINTS)[:, None]
        other = np.tile([w * 0.05, h * 0.1], (N_KEYPOINTS, 1)) + np.linspace(0, 30, N_KEYPOINTS)[:, None]
        return np.stack([other, lifter]), np.full((2, N_KEYPOINTS), 0.9)


def test_lab_keypoints_runs_pose_on_a_recording_and_follows_the_lifter(tmp_path):
    from gymvision.live.frames import Frame
    from gymvision.live.record import Recorder

    with Recorder(tmp_path, "side", "test") as rec:
        for i in range(5):
            rec.write_frame(Frame(1000.0 + i / 30, np.zeros((100, 60, 3), np.uint8), i))
    seq = lab_keypoints(tmp_path, "side", FakeEstimator(), spot=(0.5, 0.7), t0=999.5, progress=lambda m: None)
    assert len(seq) == 5 and (seq.width, seq.height) == (60, 100)
    assert seq.t[0] == pytest.approx(0.5) and seq.t[-1] == pytest.approx(0.5 + 4 / 30)
    assert seq.kps[0, 0, 0] == pytest.approx(30.0)  # the lifter (x = 0.5 * 60), not the bystander


def test_lab_report_reads_kept_keypoints_without_running_pose(tmp_path, capsys):
    t, knee = rep_profile(3, rest=172, far=60)
    seq = sequence_for_signal("knee_angle", t, knee)
    seq.save(tmp_path / "side.keypoints.json.gz")
    (tmp_path / "side.meta.json").write_text(json.dumps({"camera": "side", "t_first": 1000.0}))
    assert main(["lab-report", str(tmp_path), "--cameras", "side"]) == 0
    out = capsys.readouterr().out
    assert "side: " in out and "moves most: knee_angle" in out and "rest_side: high" in out


def test_lab_report_runs_pose_again_when_the_spot_changed(tmp_path, capsys, monkeypatch):
    t, knee = rep_profile(3, rest=172, far=60)
    seq = sequence_for_signal("knee_angle", t, knee)
    seq.meta = {"mode": "balanced", "spot": [0.5, 0.71], "t0": 1000.0}
    seq.save(tmp_path / "side.keypoints.json.gz")
    (tmp_path / "side.meta.json").write_text(json.dumps({"camera": "side", "t_first": 1000.0}))
    posed = []
    monkeypatch.setattr("gymvision.lab.lab_keypoints", lambda d, cam, est, spot, t0, **kw: posed.append(spot) or seq)
    monkeypatch.setattr("gymvision.pose.RtmlibEstimator", lambda **kw: object())
    assert main(["lab-report", str(tmp_path), "--cameras", "side", "--side-spot", "0.5,0.71"]) == 0
    assert posed == []  # same spot: the kept keypoints
    assert main(["lab-report", str(tmp_path), "--cameras", "side", "--side-spot", "0.5,0.95"]) == 0
    assert posed == [(0.5, 0.95)] and "running pose again" in capsys.readouterr().err


def test_lab_report_refuses_a_directory_without_a_recording_or_unknown_cameras(tmp_path, capsys):
    assert main(["lab-report", str(tmp_path)]) == 2
    assert "no side or front recording" in capsys.readouterr().err
    assert main(["lab-report", str(tmp_path), "--cameras", "top"]) == 2
    assert "--cameras takes side and/or front" in capsys.readouterr().err


def test_keypoint_cache_round_trips_the_lab_meta(tmp_path):
    seq = KeypointSequence(t=np.arange(3) / 30, kps=np.full((3, N_KEYPOINTS, 3), np.nan), width=10, height=20)
    seq.meta = {"mode": "balanced", "spot": [0.5, 0.71], "t0": 1000.0}
    seq.save(tmp_path / "k.json.gz")
    assert KeypointSequence.load(tmp_path / "k.json.gz").meta == seq.meta
