import dataclasses

import pytest

from gymvision.exercises import load_exercises
from gymvision.fusion.synthetic import front_camera, side_camera
from gymvision.live.coordinator import Coordinator
from gymvision.live.events import ListSink
from gymvision.live.simulate import simulated_pose_frames
from gymvision.live.worker import CameraHealth

EX = load_exercises()
CAMS = {"side": side_camera(), "front": front_camera()}


def _run(coord, frames):
    for f in frames:
        coord.handle(f, now=f.t_pose_done)
        coord.tick(now=f.t_pose_done)
    coord.tick(now=frames[-1].t_pose_done + 1.0)


def _of(sink, kind):
    return [e for e in sink.events if e["type"] == kind]


def _active(cameras=CAMS, exercises=EX, exercise="squat", **kwargs):
    sink = ListSink()
    coord = Coordinator(exercises, sink, cameras=cameras, **kwargs)
    coord.set_mode("active", exercise, now=0.0)
    return coord, sink


def test_a_simulated_squat_set_is_counted_live_from_3d():
    coord, sink = _active()
    _run(coord, simulated_pose_frames(reps=5))
    reps = _of(sink, "rep")
    assert [e["count"] for e in reps] == [1, 2, 3, 4, 5]
    assert {e["source"] for e in reps} == {"3d"}
    assert all(40.0 <= e["latency_ms"] <= 150.0 for e in reps)
    assert coord.pairer.pair_rate() > 0.95
    (idle,) = _of(sink, "set_idle")
    assert idle["count"] == 5 and idle["reason"] == "no_rep"


def test_a_front_dropout_falls_back_to_2d_without_losing_reps():
    coord, sink = _active()
    _run(coord, simulated_pose_frames(reps=5, front_gap=(4.0, 8.0)))
    reps = _of(sink, "rep")
    assert [e["count"] for e in reps] == [1, 2, 3, 4, 5]
    assert "2d" in {e["source"] for e in reps} and "3d" in {e["source"] for e in reps}


@pytest.mark.parametrize("variant", ["side_only", "no_calibration", "other_resolution"])
def test_2d_only_when_3d_is_not_allowed_or_not_possible(variant, capsys):
    exercises, cameras = EX, CAMS
    if variant == "side_only":
        exercises = {"squat": dataclasses.replace(EX["squat"], views="side_only")}
    elif variant == "no_calibration":
        cameras = None
    else:
        cameras = {k: dataclasses.replace(c, size=(720, 1280)) for k, c in CAMS.items()}
    coord, sink = _active(cameras=cameras, exercises=exercises)
    _run(coord, simulated_pose_frames(reps=3))
    reps = _of(sink, "rep")
    assert len(reps) == 3 and {e["source"] for e in reps} == {"2d"}
    if variant == "other_resolution":
        assert "calibrated" in capsys.readouterr().err


def test_mode_changes_end_the_set_and_watching_counts_nothing():
    coord, sink = _active()
    frames = simulated_pose_frames(reps=5)
    half = len(frames) // 2
    _run(coord, frames[:half])
    coord.set_mode("watching", now=frames[half].t)
    _run(coord, frames[half:])
    (idle,) = _of(sink, "set_idle")
    assert idle["reason"] == "command" and idle["count"] >= 1
    assert [e["mode"] for e in _of(sink, "mode")] == ["active", "watching"]
    assert len(_of(sink, "rep")) == idle["count"] + idle["partial_count"]


def test_reset_set_starts_set_two():
    coord, sink = _active()
    frames = simulated_pose_frames(reps=4)
    for i, f in enumerate(frames):
        coord.handle(f, now=f.t_pose_done)
        coord.tick(now=f.t_pose_done)
        if _of(sink, "rep"):  # the first rep: core says "next set" now
            coord.reset_set(now=f.t_pose_done)
            break
    _run(coord, frames[i + 1 :])
    (idle, *_) = _of(sink, "set_idle")
    assert (idle["set"], idle["reason"], idle["count"]) == (1, "command", 1)
    reps = _of(sink, "rep")
    assert [(e["set"], e["count"]) for e in reps] == [(1, 1), (2, 1), (2, 2), (2, 3)]


def test_camera_events_only_when_the_status_changes():
    sink = ListSink()
    coord = Coordinator(EX, sink)
    for status in ("starting", "ok", "ok", "no_frames"):
        coord.handle(CameraHealth("front", 1.0, status), now=1.0)
    assert [e["status"] for e in _of(sink, "camera")] == ["starting", "ok", "no_frames"]
    assert coord.state()["cameras"]["front"]["status"] == "no_frames"


def test_unknown_exercise_or_mode_is_an_error():
    coord = Coordinator(EX, ListSink())
    with pytest.raises(ValueError, match="exercise"):
        coord.set_mode("active", "zumba")
    with pytest.raises(ValueError, match="mode"):
        coord.set_mode("dancing")


def test_the_live_counter_knows_the_side_frames_size_and_rejects_reps_it_did_not_see(capsys):
    """LiveCounter gets frame_size from the side camera's frames, so LiveConfig.outside_image_fraction applies: a 2D
    rep whose moving joint (the knee) the pose model placed outside the image is rejected, not counted."""
    coord, sink = _active(cameras=None)
    frames = simulated_pose_frames(reps=3)
    side = next(f for f in frames if f.camera == "side")
    off_image = [
        dataclasses.replace(f, kps=f.kps + [f.width, 0.0, 0.0]) if f.camera == "side" else f for f in frames
    ]  # the whole lifter one image width to the right, still confident
    _run(coord, off_image)
    assert coord.counter.frame_size == (side.width, side.height)
    assert _of(sink, "rep") == []
    rejected = _of(sink, "rep_rejected")
    assert len(rejected) == 3 and all("outside the image" in e["reason"] for e in rejected)
    assert {e["code"] for e in rejected} == {"outside_image"}
    coord.set_mode("active", "squat", now=frames[-1].t_pose_done + 2.0)  # a new counter: given the size at once
    assert coord.counter.frame_size == (side.width, side.height)
    # and says so on stderr: the events are not kept, and a missed rep is looked into after the workout
    said = [line for line in capsys.readouterr().err.splitlines() if line.startswith("rep rejected")]
    assert len(said) == len(rejected) and rejected[0]["code"] in said[0] and rejected[0]["reason"] in said[0]


def test_front_times_are_corrected_by_the_calibrated_offset_before_pairing():
    """The front pipeline stamps 50 ms early (time_offset_s.front = 0.05): corrected, each side frame pairs with the
    front frame of the same instant (11 ms out of phase), not the one a frame later (6 ms by the raw stamps)."""
    frames = simulated_pose_frames(reps=3, front_offset_s=0.05)
    coord, sink = _active(front_offset=0.05)
    _run(coord, frames)
    assert coord.pairer.front_offset == 0.05
    assert coord.pairer.pair_rate() > 0.95 and coord.pairer.mean_abs_dt_ms() == pytest.approx(11.0, abs=0.1)
    assert [e["count"] for e in _of(sink, "rep")] == [1, 2, 3] and {e["source"] for e in _of(sink, "rep")} == {"3d"}
    raw, _ = _active()
    _run(raw, frames)
    assert raw.pairer.mean_abs_dt_ms() == pytest.approx(50.0 - 11.0 - 1000 / 30, abs=0.1)  # paired a frame off


def test_health_names_the_process_so_core_sees_a_restart():
    """/health's boot_id is made once per vision process: core tells a restarted vision (whose counters start
    again) from one whose counters only grew."""
    import subprocess
    import sys
    import uuid

    first = Coordinator(EX, ListSink(), cameras=CAMS).state()["boot_id"]
    assert uuid.UUID(first) and Coordinator(EX, ListSink(), cameras=CAMS).state()["boot_id"] == first
    code = "from gymvision.live.coordinator import Coordinator, BOOT_ID; print(BOOT_ID)"
    other = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True).stdout.strip()
    assert uuid.UUID(other) and other != first


def test_a_camera_whose_frames_are_not_the_calibrated_size_is_reported_and_counted_in_2d(capsys):
    """A calibration made at another size (another webcam, a changed --side-size) is not used for 3D: the camera is
    named on stderr (once per mismatch) and in /health, and counting falls back to the side view."""
    side = next(f for f in simulated_pose_frames(reps=1) if f.camera == "side")
    cameras = {**CAMS, "side": dataclasses.replace(CAMS["side"], size=(720, 1280))}
    coord, sink = _active(cameras=cameras)
    frames = simulated_pose_frames(reps=3)
    _run(coord, frames)
    assert {e["source"] for e in _of(sink, "rep")} == {"2d"} and len(_of(sink, "rep")) == 3
    err = capsys.readouterr().err
    assert err.count("warning: side camera:") == 1
    assert f"frames {side.width}x{side.height}, calibrated at 720x1280" in err and "front" not in err
    coord.handle(CameraHealth("side", 1.0, "ok"), now=1.0)
    coord.handle(CameraHealth("front", 1.0, "ok", message="all good"), now=1.0)
    cams = coord.state()["cameras"]
    assert "calibrated at 720x1280" in cams["side"]["message"] and cams["side"]["status"] == "ok"
    assert "3D counting is off" in cams["side"]["message"]
    assert cams["front"]["message"] == "all good"
    events = {e["camera"]: e for e in _of(sink, "camera")}
    assert events["side"]["message"] == cams["side"]["message"]  # core hears the same from events as from /health
    assert events["front"]["message"] == "all good"


def test_a_size_problem_clears_when_the_frames_match_and_is_said_again_after_off_and_on(capsys):
    cameras = {**CAMS, "side": dataclasses.replace(CAMS["side"], size=(720, 1280))}
    coord, _ = _active(cameras=cameras)
    side = next(f for f in simulated_pose_frames(reps=1) if f.camera == "side")
    small = dataclasses.replace(side, width=720, height=1280)
    coord.handle(side, now=side.t_pose_done)
    assert set(coord.size_problems) == {"side"}
    coord.handle(small, now=side.t_pose_done)
    assert coord.size_problems == {}
    coord.handle(CameraHealth("side", 1.0, "ok"), now=1.0)
    assert coord.state()["cameras"]["side"]["message"] == ""
    coord.handle(side, now=side.t_pose_done)
    coord.set_mode("off", now=2.0)
    assert coord.size_problems == {}
    coord.set_mode("active", "squat", now=3.0)
    coord.handle(side, now=side.t_pose_done)
    assert capsys.readouterr().err.count("warning: side camera:") == 3  # first, after matching, after off -> on


def test_the_size_check_runs_whatever_the_mode(capsys):
    cameras = {**CAMS, "front": dataclasses.replace(CAMS["front"], size=(1920, 1080))}
    coord, _ = _active(cameras=cameras)
    coord.set_mode("watching", now=0.0)
    for f in simulated_pose_frames(reps=1)[:10]:
        coord.handle(f, now=f.t_pose_done)
    assert "warning: front camera:" in capsys.readouterr().err


def test_frames_of_the_calibrated_size_raise_nothing(capsys):
    coord, sink = _active()
    _run(coord, simulated_pose_frames(reps=1))
    coord.handle(CameraHealth("side", 1.0, "ok"), now=1.0)
    assert "warning" not in capsys.readouterr().err and coord.state()["cameras"]["side"]["message"] == ""


def test_pairing_stats_reset_when_the_cameras_start():
    coord, _ = _active()
    _run(coord, simulated_pose_frames(reps=1))
    assert coord.pairer.stats["side"] > 0
    coord.set_mode("watching", now=100.0)
    assert coord.pairer.stats["side"] > 0  # still on: no reset
    coord.set_mode("off", now=101.0)
    coord.set_mode("watching", now=102.0)
    assert coord.pairer.stats["side"] == 0 and coord.pairer.stats["paired"] == 0
    assert coord.state()["pairing"]["lag_p50_ms"] is None


def test_watching_to_active_does_not_reset_the_pairing_stats():
    coord, _ = _active()
    coord.set_mode("watching", now=0.5)
    _run(coord, simulated_pose_frames(reps=1))
    before = dict(coord.pairer.stats)
    assert before["side"] > 0
    coord.set_mode("active", "squat", now=100.0)
    assert coord.pairer.stats == before
