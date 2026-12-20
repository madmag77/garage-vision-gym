import queue
import threading
import time
from pathlib import Path

import numpy as np
import pytest
from test_worker import FakeEstimator, ListSource

from gymvision.exercises import load_exercises
from gymvision.fusion.synthetic import front_camera, side_camera
from gymvision.live.app import LiveApp
from gymvision.live.clips import ClipDone
from gymvision.live.coordinator import Coordinator
from gymvision.live.events import ListSink
from gymvision.live.frames import Frame
from gymvision.live.record import iter_recording
from gymvision.live.simulate import sim_spec, simulate_camera_main
from gymvision.live.worker import CameraConfig, CameraHealth, PoseConfig, run_camera


def test_run_camera_records_the_clip_it_is_told_to(tmp_path):
    rng = np.random.default_rng(0)
    t0 = time.time()
    frames = [Frame(t0 + i / 30, rng.integers(0, 255, (64, 96, 3), dtype=np.uint8), i) for i in range(60)]
    commands: queue.Queue = queue.Queue()
    commands.put({"command": "record_start", "clip": "s1/set1", "t_from": t0 - 5})
    commands.put({"command": "record_stop", "clip": "s1/set1", "t_to": frames[40].t, "discard": False})
    out, stop = [], threading.Event()
    config = CameraConfig("side", "test:", rotate=0, clips_dir=str(tmp_path), clip_encoder="libx264")
    run_camera(
        config, PoseConfig(), out.append, stop, estimator=FakeEstimator(),
        source_factory=lambda spec, rotate, **kw: ListSource(frames), health_seconds=0.05, commands=commands,
    )  # fmt: skip
    (done,) = [o for o in out if isinstance(o, ClipDone)]
    assert done.status == "saved" and done.file == "s1/set1/side.h264" and done.frames == 41
    assert done.t_start == pytest.approx(t0) and done.t_end == pytest.approx(frames[40].t)
    assert len(list(iter_recording(tmp_path / "s1" / "set1", "side"))) == 41
    assert isinstance(out[-1], CameraHealth) and out[-1].status == "stopped"


def _run(app):
    stop = threading.Event()
    runner = threading.Thread(target=app.run, args=(stop,), daemon=True)
    runner.start()
    return stop, runner


def _wait_for(sink, n, kind="recording", timeout=30.0):
    deadline = time.monotonic() + timeout
    while len([e for e in sink.events if e["type"] == kind]) < n:
        assert time.monotonic() < deadline, f"timed out waiting for {n} {kind} events: {sink.events[-5:]}"
        time.sleep(0.05)
    return [e for e in sink.events if e["type"] == kind]


def _app(sink):
    coord = Coordinator(load_exercises(), sink, cameras={"side": side_camera(), "front": front_camera()})
    spec = sim_spec(3, 1.0, time.time() + 2.0, loop=True)
    cams = [CameraConfig("side", spec), CameraConfig("front", spec)]
    return LiveApp(cams, PoseConfig(), coord, worker_target=simulate_camera_main)


def test_record_commands_reach_every_camera_and_come_back_as_recording_events():
    sink = ListSink()
    app = _app(sink)
    with pytest.raises(ValueError, match="clip"):
        app.submit({"command": "record_start", "clip": "../etc", "t_from": 1.0})
    stop, runner = _run(app)
    try:
        app.submit({"mode": "active", "exercise": "squat"})
        app.submit({"command": "record_start", "clip": "s1/set1", "t_from": time.time()})
        app.submit({"command": "record_stop", "clip": "s1/set1", "t_to": time.time() + 1.0, "discard": False})
        events = _wait_for(sink, 2)
    finally:
        stop.set()
        runner.join(timeout=30)
    assert sorted(e["camera"] for e in events) == ["front", "side"]
    assert {(e["clip"], e["status"]) for e in events} == {("s1/set1", "empty")}  # the simulator records nothing


def test_ending_the_workout_still_delivers_the_last_sets_clips():
    """record_stop then off, as core sends them at the end of a workout: the cameras stop (their previews still
    buffered in the item queue must not keep them from exiting) and both clips still come back as events."""
    sink = ListSink()
    app = _app(sink)
    stop, runner = _run(app)
    try:
        app.submit({"mode": "active", "exercise": "squat"})
        _wait_for(sink, 1, kind="rep")  # the simulated cameras are running and their items flowing
        app.submit({"command": "record_start", "clip": "s1/last", "t_from": time.time() - 5})
        app.submit({"command": "record_stop", "clip": "s1/last", "t_to": time.time(), "discard": False})
        app.submit({"mode": "off"})
        events = _wait_for(sink, 2)
        modes = _wait_for(sink, 2, kind="mode")
    finally:
        stop.set()
        runner.join(timeout=30)
    assert sorted(e["camera"] for e in events) == ["front", "side"] and {e["clip"] for e in events} == {"s1/last"}
    assert modes[-1]["mode"] == "off" and app.state()["workers"] == {}


def test_record_start_with_the_cameras_off_is_reported():
    sink = ListSink()
    app = _app(sink)
    stop, runner = _run(app)
    try:
        app.submit({"command": "record_start", "clip": "s1/set1", "t_from": time.time()})
        events = _wait_for(sink, 2)
    finally:
        stop.set()
        runner.join(timeout=30)
    assert {(e["status"], e["message"]) for e in events} == {("error", "cameras are off")}


def test_live_passes_the_clip_options_to_the_cameras_and_the_simulator_starts_when_they_do(monkeypatch, tmp_path):
    from gymvision.cli import main

    made = []
    real_init = LiveApp.__init__

    def init(self, cameras, *args, **kwargs):
        made.append((cameras, kwargs.get("prepare")))
        real_init(self, cameras, *args, **kwargs)

    monkeypatch.setattr(LiveApp, "__init__", init)
    monkeypatch.setattr(LiveApp, "run", lambda self, stop=None: None)  # no cameras
    base = ["live", "--exercise", "squat", "--events", "none", "--control-port", "0"]
    assert main([*base, "--side", "file:side.mp4", "--front", "listen:5800", "--no-calibration", "--clips",
                 str(tmp_path), "--clip-encoder", "libx264", "--clip-bitrate", "4000000", "--clips-min-free-gb",
                 "5"]) == 0  # fmt: skip
    cams, prepare = made[-1]
    assert [(c.name, c.clips_dir) for c in cams] == [("side", str(tmp_path)), ("front", str(tmp_path))]
    assert [c.clips_min_free_gb for c in cams] == [5.0, 5.0]
    assert (cams[0].clip_encoder, cams[0].clip_bitrate) == ("libx264", 4_000_000) and prepare is None
    assert main([*base, "--simulate", "--sim-loop"]) == 0
    cams, prepare = made[-1]
    before = time.time()
    started = prepare(cams)
    assert [c.name for c in started] == ["side", "front"]
    _, reps, speed, t0, loop = started[0].source.split(":")
    assert loop == "loop" and float(t0) >= before + 3.0 - 0.01 and started[1].source == started[0].source


def test_the_clips_root_is_guarded_like_a_recording_directory(monkeypatch, tmp_path, capsys):
    from gymvision.cli import main
    from gymvision.live.record import DEFAULT_RECORDINGS, clips_root

    assert clips_root(None, env={}) == DEFAULT_RECORDINGS  # where deploy/compose.yaml puts them
    assert clips_root(None, env={"GYM_RECORDINGS": str(tmp_path)}) == tmp_path  # no timestamped subdirectory
    with pytest.raises(ValueError, match="absolute"):
        clips_root(Path("clips"))
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    with pytest.raises(ValueError, match="git work tree"):
        clips_root(repo / "clips")  # clips are video of people: never in a repo
    assert clips_root(repo / "clips", force=True) == repo / "clips"

    made = []
    real_init = LiveApp.__init__

    def init(self, cameras, *args, **kwargs):
        made.append(cameras)
        real_init(self, cameras, *args, **kwargs)

    monkeypatch.setattr(LiveApp, "__init__", init)
    monkeypatch.setattr(LiveApp, "run", lambda self, stop=None: None)
    base = ["live", "--exercise", "squat", "--events", "none", "--control-port", "0", "--side", "file:side.mp4",
            "--no-calibration"]  # fmt: skip
    assert main([*base, "--clips", str(repo / "clips")]) == 2
    assert "git work tree" in capsys.readouterr().err and made == []
    assert main([*base, "--clips", "clips"]) == 2
    assert main([*base, "--clips", str(repo / "clips"), "--force"]) == 0
    monkeypatch.setenv("GYM_RECORDINGS", str(tmp_path / "recs"))
    assert main([*base, "--clips"]) == 0 and made[-1][0].clips_dir == str(tmp_path / "recs")
    assert main(base) == 0 and made[-1][0].clips_dir is None  # no --clips: no clips
