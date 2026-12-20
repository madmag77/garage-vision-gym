import json
import threading
import time
import urllib.error
import urllib.request

import pytest

from gymvision.cli import main
from gymvision.exercises import load_exercises
from gymvision.fusion.synthetic import front_camera, side_camera
from gymvision.live.app import LiveApp
from gymvision.live.control import serve_control
from gymvision.live.coordinator import Coordinator
from gymvision.live.events import ListSink
from gymvision.live.simulate import sim_spec, simulate_camera_main
from gymvision.live.worker import CameraConfig, PoseConfig

from h264 import free_port
from replay_worker import crash_front_main, endless_front_main, fast_camera_main, slow_camera_main, slow_stop_main


def _app(reps=2, speed=8.0):
    spec = sim_spec(reps, speed, time.time() + 2.0)
    cams = [CameraConfig("side", spec), CameraConfig("front", spec)]
    sink = ListSink()
    coord = Coordinator(load_exercises(), sink, cameras={"side": side_camera(), "front": front_camera()})
    app = LiveApp(cams, PoseConfig(), coord, worker_target=simulate_camera_main, exit_at_end=True)
    return app, sink


def test_two_simulated_camera_processes_are_counted_end_to_end():
    app, sink = _app()
    app.submit({"mode": "active", "exercise": "squat"})
    app.run()
    reps = [e for e in sink.events if e["type"] == "rep"]
    assert [e["count"] for e in reps] == [1, 2] and {e["source"] for e in reps} == {"3d"}
    assert any(e["type"] == "set_idle" for e in sink.events)
    assert app.preview("side") is not None


def _http(port, path, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=data, method="POST" if data else "GET")
    with urllib.request.urlopen(req, timeout=2) as resp:
        return resp.status, resp.read()


def test_control_health_and_preview_endpoints():
    app, sink = _app(reps=1)
    port = free_port()
    server = serve_control(app, port, host="127.0.0.1")
    stop = threading.Event()
    runner = threading.Thread(target=app.run, args=(stop,), daemon=True)
    runner.start()
    try:
        assert _http(port, "/control", {"mode": "active", "exercise": "squat"})[0] == 200
        deadline = time.monotonic() + 10
        while app.preview("front") is None and time.monotonic() < deadline:
            time.sleep(0.05)
        status, body = _http(port, "/health")
        state = json.loads(body)
        assert status == 200 and state["mode"] == "active" and state["exercise"] == "squat"
        status, jpeg = _http(port, "/preview/front.jpg")
        assert status == 200 and jpeg[:2] == b"\xff\xd8"
        with pytest.raises(urllib.error.HTTPError) as err:
            _http(port, "/control", {"mode": "active", "exercise": "zumba"})
        err.value.close()
        assert err.value.code == 400
        with pytest.raises(urllib.error.HTTPError) as err:
            _http(port, "/preview/back.jpg")
        err.value.close()
        assert err.value.code == 404
        assert _http(port, "/control", {"mode": "off"})[0] == 200
    finally:
        stop.set()
        runner.join(timeout=10)
        server.shutdown()
        server.server_close()
    assert not runner.is_alive()
    assert [e["mode"] for e in sink.events if e["type"] == "mode"][-1] == "off"
    assert app.preview("front") is None and app.state()["cameras"] == {}  # "off" clears pictures and health


def test_a_command_that_arrives_as_the_loop_stops_is_still_applied():
    app, sink = _app()
    app.submit({"mode": "watching"})
    stop = threading.Event()
    stop.set()  # run() stops at once; the command is applied on the way out, without starting a camera
    app.run(stop)
    assert [e["mode"] for e in sink.events if e["type"] == "mode"] == ["watching"]
    assert app.state()["workers"] == {}


def test_off_then_on_again_starts_fresh():
    app, sink = _app(reps=1)
    app.submit({"mode": "watching"})
    app._apply_commands()
    first = app._items
    assert set(app.state()["workers"]) == {"side", "front"}
    app.submit({"mode": "off"})
    app._apply_commands()
    assert app.state()["workers"] == {}
    app.submit({"mode": "watching"})
    app._apply_commands()
    assert app._items is not first  # a new queue: nothing from the stopped processes
    app._stop_workers()
    assert [e["mode"] for e in sink.events if e["type"] == "mode"] == ["watching", "off", "watching"]


def _handlers():
    import signal

    return signal.getsignal(signal.SIGINT), signal.getsignal(signal.SIGTERM)


def test_the_live_command_leaves_the_signal_handlers_as_it_found_them(monkeypatch):
    """Even when the run fails. (A real run is checked too, in test_live_simulate_command.)"""
    before, during = _handlers(), []

    def run(self, stop=None):
        during.append(_handlers())
        raise RuntimeError("a camera process failed")

    monkeypatch.setattr(LiveApp, "run", run)
    argv = ["live", "--simulate", "--exercise", "squat", "--events", "none", "--control-port", "0"]
    assert main(argv) != 0  # main reports the error
    assert during[0][0] is not before[0] and during[0][1] is not before[1]  # SIGINT/SIGTERM stop the loop
    assert _handlers() == before


def test_live_simulate_command(capsys):
    before = _handlers()
    argv = ["live", "--simulate", "--sim-reps", "2", "--sim-speed", "8", "--exercise", "squat", "--events", "-",
            "--control-port", "0", "--exit-at-end"]  # fmt: skip
    assert main(argv) == 0
    assert _handlers() == before
    out = capsys.readouterr().out
    events = [json.loads(line) for line in out.splitlines() if line.startswith("{")]
    assert [e["count"] for e in events if e["type"] == "rep"] == [1, 2]
    assert "2 reps" in out


def test_live_takes_the_front_time_offset_from_the_active_calibration(tmp_path, monkeypatch):
    """`calibrate timesync` stores time_offset_s.front; vision-live adds it to front frame times before pairing."""
    from gymvision.calib.board import BoardSpec
    from gymvision.calib.extrinsics import Extrinsics
    from gymvision.calib.intrinsics import Intrinsics
    from gymvision.calib.store import activate, build_calibration

    side, front = side_camera(), front_camera()
    R = front.R @ side.R.T
    cal = build_calibration(
        Intrinsics("side", side.K, side.dist, side.size, 0.2, 24, 0.9, "standard"),
        Intrinsics("front", front.K, front.dist, front.size, 0.2, 24, 0.9, "rational"),
        Extrinsics(R, front.t - R @ side.t, 0.4, 15), BoardSpec(),
    ).with_time_offset("front", 0.0375)  # fmt: skip
    activate(tmp_path, cal.save(tmp_path))
    seen = []
    monkeypatch.setattr(LiveApp, "run", lambda self, stop=None: seen.append(self.coordinator))  # no cameras
    argv = ["live", "--side", "file:side.mp4", "--front", "listen:5800", "--exercise", "squat", "--events", "none",
            "--control-port", "0", "--calibration-dir", str(tmp_path)]  # fmt: skip
    assert main(argv) == 0
    (coord,) = seen
    assert coord.pairer.front_offset == 0.0375 and coord.cameras is not None
    assert main([*argv, "--no-calibration"]) == 0
    assert seen[1].pairer.front_offset == 0.0 and seen[1].cameras is None


class _ItemLog:
    """Stands in for the Coordinator: keeps what the camera processes send."""

    exercises: dict = {}

    def __init__(self):
        self.items, self.previews = [], {}

    def handle(self, item, now=None):
        self.items.append(item)

    def tick(self, now=None):
        pass

    def set_mode(self, mode, exercise=None, now=None):
        pass

    def reset_set(self, now=None):
        pass

    def state(self):
        return {}

    def _clock(self):
        return time.time()


def test_two_replayed_cameras_starting_at_different_moments_stay_aligned(tmp_path):
    """`live --side rec:... --front rec:...`: each camera process loads its models at its own pace (here the front
    one starts ~2 s later), yet frames recorded 450 ms apart come out 450 ms apart, and none is lost to the wait."""
    import numpy as np

    from gymvision.live.frames import Frame, PoseFrame
    from gymvision.live.record import Recorder
    from gymvision.live.sources import replay_anchor

    image = np.zeros((48, 64, 3), np.uint8)
    for cam, t0 in (("side", 1000.0), ("front", 1000.45)):
        with Recorder(tmp_path, cam, "test") as rec:
            for i in range(30):
                rec.write_frame(Frame(t0 + i / 30, image, i))
    specs = [f"rec:{tmp_path}:side", f"rec:{tmp_path}:front"]
    epoch = replay_anchor(specs).recorded
    cams = [CameraConfig(name, spec, rotate=0, replay_from=epoch) for name, spec in zip(("side", "front"), specs)]
    log = _ItemLog()
    app = LiveApp(cams, PoseConfig(), log, worker_target=slow_camera_main)
    app.submit({"mode": "watching"})
    stop = threading.Event()

    def frames(camera):
        return {i.seq: i.t for i in log.items if isinstance(i, PoseFrame) and i.camera == camera}

    def watch():
        deadline = time.monotonic() + 30.0
        while time.monotonic() < deadline and not (len(frames("side")) == 30 and len(frames("front")) == 30):
            time.sleep(0.05)
        stop.set()

    threading.Thread(target=watch, daemon=True).start()
    app.run(stop)
    side, front = frames("side"), frames("front")
    assert sorted(side) == sorted(front) == list(range(30))  # nothing dropped while the slower camera loaded
    assert [front[i] - side[i] for i in range(30)] == pytest.approx([0.450] * 30, abs=1e-6)


def test_live_starts_replayed_cameras_together(tmp_path, monkeypatch):
    import numpy as np

    from gymvision.live.frames import Frame
    from gymvision.live.record import Recorder

    image = np.zeros((48, 64, 3), np.uint8)
    for cam, t0 in (("side", 1000.0), ("front", 1000.45)):
        with Recorder(tmp_path, cam, "test") as rec:
            rec.write_frame(Frame(t0, image, 0))
    seen = []
    monkeypatch.setattr(LiveApp, "run", lambda self, stop=None: seen.append(self.cameras))  # no cameras
    base = ["live", "--exercise", "squat", "--events", "none", "--control-port", "0", "--no-calibration"]
    assert main([*base, "--side", f"rec:{tmp_path}:side", "--front", f"rec:{tmp_path}:front"]) == 0
    assert [c.replay_from for c in seen[0]] == [1000.0, 1000.0]  # one shared epoch: the earliest first frame
    assert main([*base, "--side", f"rec:{tmp_path}:side", "--front", "listen:5800"]) == 0
    assert [c.replay_from for c in seen[1]] == [1000.0, None]  # a live camera is not a replay


def _replay_cameras(directory, frames=30):
    """Two recorded cameras 450 ms apart, as `live --side rec:... --front rec:...` replays them."""
    import numpy as np

    from gymvision.live.frames import Frame
    from gymvision.live.record import Recorder
    from gymvision.live.sources import replay_anchor

    image = np.zeros((48, 64, 3), np.uint8)
    for cam, t0 in (("side", 1000.0), ("front", 1000.45)):
        with Recorder(directory, cam, "test") as rec:
            for i in range(frames):
                rec.write_frame(Frame(t0 + i / 30, image, i))
    specs = [f"rec:{directory}:side", f"rec:{directory}:front"]
    epoch = replay_anchor(specs).recorded
    return [CameraConfig(name, spec, rotate=0, replay_from=epoch) for name, spec in zip(("side", "front"), specs)]


def _until(cond, timeout=15.0):
    deadline = time.monotonic() + timeout
    while not cond() and time.monotonic() < deadline:
        time.sleep(0.02)
    return cond()


def test_every_start_records_into_a_new_directory(tmp_path):
    """`live --record DIR`: off -> active -> off -> active records two sessions, and the second start does not fail
    on the first one's files (a Recorder never overwrites)."""
    from dataclasses import replace

    from gymvision.live.frames import PoseFrame

    out = tmp_path / "out"
    cams = [replace(c, record_dir=str(out)) for c in _replay_cameras(tmp_path / "in", frames=60)]
    log = _ItemLog()
    log.exercises = {"squat": object()}
    app = LiveApp(cams, PoseConfig(), log, worker_target=fast_camera_main)
    stop = threading.Event()
    runner = threading.Thread(target=app.run, args=(stop,), daemon=True)
    runner.start()

    def poses(since):
        return {i.camera for i in log.items[since:] if isinstance(i, PoseFrame)}

    try:
        for _ in range(2):
            n0 = len(log.items)
            app.submit({"mode": "active", "exercise": "squat"})
            assert _until(lambda: poses(n0) == {"side", "front"})  # both cameras, in both sessions
            app.submit({"mode": "off"})
            assert _until(lambda: not app.state()["workers"])
    finally:
        stop.set()
        runner.join(timeout=20)
    errors = [i for i in log.items if getattr(i, "status", None) == "error"]
    assert errors == []
    sessions = sorted(out.iterdir())
    assert len(sessions) == 2 and sessions[0].name.endswith("-1") and sessions[1].name.endswith("-2")
    for session in sessions:
        assert {p.name for p in session.glob("*.meta.json")} == {"side.meta.json", "front.meta.json"}


def test_live_record_uses_the_recordings_root_and_its_guards(tmp_path, monkeypatch, capsys):
    seen = []
    monkeypatch.setattr(LiveApp, "run", lambda self, stop=None: seen.append(self.cameras))  # no cameras
    monkeypatch.setenv("GYM_RECORDINGS", str(tmp_path / "recs"))
    base = ["live", "--side", "file:side.mp4", "--exercise", "squat", "--events", "none", "--control-port", "0",
            "--no-calibration"]  # fmt: skip
    assert main([*base, "--record"]) == 0  # no DIR: a new directory under $GYM_RECORDINGS
    (cam,) = seen[0]
    assert cam.record_dir is not None and str(cam.record_dir).startswith(str(tmp_path / "recs") + "/")
    assert main([*base, "--record", str(tmp_path / "mine")]) == 0
    assert seen[1][0].record_dir == str(tmp_path / "mine")
    assert main(base) == 0 and seen[2][0].record_dir is None
    monkeypatch.chdir(tmp_path)
    assert main([*base, "--record", "relative"]) == 2
    assert "absolute" in capsys.readouterr().err
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    assert main([*base, "--record", str(repo / "rec")]) == 2
    assert "git work tree" in capsys.readouterr().err
    assert main([*base, "--record", str(repo / "rec"), "--force"]) == 0
    assert len(seen) == 4


def test_a_camera_process_that_dies_hard_does_not_stall_the_other_one(tmp_path):
    """A replayed front camera's process is killed while it loads its models: LiveApp notices within about a second,
    reports the camera as an error and breaks the start barrier, so the side camera replays without waiting out the
    barrier's timeout. The next start brings up fresh processes."""
    from gymvision.live.frames import PoseFrame
    from gymvision.live.worker import CameraHealth, ReplayStart

    assert ReplayStart.timeout_s <= 60.0
    log = _ItemLog()
    app = LiveApp(_replay_cameras(tmp_path, frames=60), PoseConfig(), log, worker_target=crash_front_main)
    stop = threading.Event()
    runner = threading.Thread(target=app.run, args=(stop,), daemon=True)
    app.submit({"mode": "watching"})
    t0 = time.monotonic()
    runner.start()
    try:
        assert _until(lambda: any(isinstance(i, PoseFrame) and i.camera == "side" for i in log.items), timeout=8.0)
        assert time.monotonic() - t0 < 5.0
        errors = [i for i in log.items if isinstance(i, CameraHealth) and i.camera == "front" and i.status == "error"]
        assert len(errors) == 1 and "exit" in errors[0].message
        first_side = app._procs["side"]
        n0 = len(log.items)
        app.submit({"mode": "watching"})  # a start with a dead camera process starts both again
        assert _until(lambda: any(getattr(i, "status", None) == "starting" for i in log.items[n0:]))
        assert app._procs["side"] is not first_side
    finally:
        stop.set()
        runner.join(timeout=20)
    assert not runner.is_alive()


def _raw_post(port, body: bytes, length=None, wait=3.0) -> bytes:
    """POST /control with any Content-Length; the response's status line, or what happened instead."""
    import socket

    with socket.create_connection(("127.0.0.1", port)) as s:
        s.settimeout(wait)
        cl = str(len(body) if length is None else length).encode()
        s.sendall(b"POST /control HTTP/1.1\r\nHost: x\r\nContent-Length: " + cl + b"\r\n\r\n" + body)
        try:
            data = s.recv(200)
        except TimeoutError:
            return b"<no answer>"
    return data.split(b"\r\n")[0] or b"<closed>"


@pytest.mark.parametrize(
    "body, length, status",
    [
        (b'{"mode":"active","exercise":["squat"]}', None, b"400"),
        (b'{"mode":"active","exercise":{}}', None, b"400"),
        (b'{"mode":"active","exercise":7}', None, b"400"),
        (b'{"mode":["off"]}', None, b"400"),
        (b'{"mode":{}}', None, b"400"),
        (b'{"command":["reset_set"]}', None, b"400"),
        (b'{"mode":"off","command":"reset_set"}', None, b"400"),
        (b"{nope", None, b"400"),
        (b"{}", "abc", b"400"),
        (b'{"mode":"off"}', -1, b"400"),
        (b'{"mode":"off"}', 10**9, b"413"),
        (b'{"mode":"off"}', 100, b"408"),  # a body shorter than its Content-Length: the handler gives up
        (b'{"mode":"active","exercise":"squat"}', None, b"200"),
    ],
)
def test_control_rejects_bad_commands_and_bad_lengths(body, length, status):
    app = LiveApp([], PoseConfig(), Coordinator(load_exercises(), ListSink()))
    server = serve_control(app, 0, host="127.0.0.1", timeout=0.5)
    try:
        line = _raw_post(server.server_address[1], body, length)
        assert line.split(b" ")[1:2] == [status], line
        assert app._commands.qsize() == (1 if status == b"200" else 0)
    finally:
        server.shutdown()
        server.server_close()


def test_exit_at_end_stops_when_the_side_replay_ends_although_the_live_front_keeps_sending(tmp_path):
    """`live --side file:... --front listen:5800 --exit-at-end` (the box replay with the fake Pi): the front stream
    never ends by itself, so draining "until nothing comes" must not wait for it once the side replay has ended."""
    from dataclasses import replace

    from gymvision.live.frames import PoseFrame

    side = replace(_replay_cameras(tmp_path, frames=30)[0], replay_from=None)
    log = _ItemLog()
    app = LiveApp([side, CameraConfig("front", "listen:0")], PoseConfig(), log, worker_target=endless_front_main,
                  exit_at_end=True)  # fmt: skip
    app.submit({"mode": "watching"})
    stop = threading.Event()
    runner = threading.Thread(target=app.run, args=(stop,), daemon=True)
    runner.start()
    runner.join(timeout=15)
    stop.set()  # only to clean up if it hung
    hung = runner.is_alive()
    runner.join(timeout=10)
    assert not hung
    assert sorted(i.seq for i in log.items if isinstance(i, PoseFrame) and i.camera == "side") == list(range(30))


def test_live_control_host(monkeypatch):
    import gymvision.live.control as control

    bound, real = [], control.serve_control

    def serve(app, port, host="127.0.0.1", **kwargs):
        bound.append((host, port))
        return real(app, 0, host="127.0.0.1")

    monkeypatch.setattr(control, "serve_control", serve)
    monkeypatch.setattr(LiveApp, "run", lambda self, stop=None: None)  # no cameras
    base = ["live", "--side", "file:side.mp4", "--exercise", "squat", "--events", "none", "--no-calibration"]
    assert main([*base, "--control-port", "8191"]) == 0
    assert main([*base, "--control-port", "8191", "--control-host", "0.0.0.0"]) == 0
    assert bound == [("127.0.0.1", 8191), ("0.0.0.0", 8191)]


def test_off_waits_for_a_camera_process_to_finish_its_recording(tmp_path):
    """Stopping a camera can take seconds (its capture thread, then the recorder closing the video and writing
    meta.json): "off" waits up to 15 s before it terminates the process."""
    log = _ItemLog()
    app = LiveApp(
        [CameraConfig("side", "x", record_dir=str(tmp_path))], PoseConfig(), log, worker_target=slow_stop_main
    )
    app.submit({"mode": "watching"})
    app._apply_commands()
    app.submit({"mode": "off"})
    app._apply_commands()
    assert [p.name for p in tmp_path.glob("*/closed")] == ["closed"]


def test_health_is_safe_to_read_while_the_loop_handles_items():
    """GET /health runs in the control server's thread while the main loop adds cameras, sources and pairs."""
    import queue
    import sys

    from gymvision.live.worker import CameraHealth

    app = LiveApp([], PoseConfig(), Coordinator(load_exercises(), ListSink()))
    app._items = queue.Queue()  # fed directly, without camera processes
    switch = sys.getswitchinterval()
    sys.setswitchinterval(1e-6)  # switch threads often, so the race shows
    errors, done = [], threading.Event()

    def read():
        while not done.is_set():
            try:
                json.dumps(app.state(), default=str)
            except Exception as exc:  # noqa: BLE001
                errors.append(exc)
                return

    reader = threading.Thread(target=read, daemon=True)
    reader.start()
    try:
        for i in range(3000):
            app._items.put(CameraHealth(f"cam{i}", float(i), "ok"))
            app._drain(0.0)
    finally:
        done.set()
        reader.join(timeout=10)
        sys.setswitchinterval(switch)
    assert errors == []


class _Flaky(_ItemLog):
    """A coordinator whose handle() and tick() each raise once (a bug on one odd frame)."""

    def __init__(self):
        super().__init__()
        self.raised = {"handle": False, "tick": False}

    def _once(self, what):
        if not self.raised[what]:
            self.raised[what] = True
            raise ValueError(f"{what} failed")

    def handle(self, item, now=None):
        self._once("handle")
        super().handle(item, now)

    def tick(self, now=None):
        self._once("tick")


def test_an_item_the_coordinator_fails_on_is_dropped_and_the_loop_goes_on(caplog):
    import logging
    import queue

    log = _Flaky()
    app = LiveApp([], PoseConfig(), log)
    app._items = queue.Queue()  # fed directly, without camera processes
    for i in range(3):
        app._items.put(i)
    stop = threading.Event()
    failed = []
    runner = threading.Thread(target=lambda: failed.append(app.run(stop) or False), daemon=True)
    with caplog.at_level(logging.ERROR, logger="gymvision.live.app"):
        runner.start()
        try:
            assert _until(lambda: log.items == [1, 2], timeout=5.0)
            assert runner.is_alive()
        finally:
            stop.set()
            runner.join(timeout=10)
    assert failed == [False]  # run() returned instead of raising
    assert log.raised == {"handle": True, "tick": True}
    messages = [r.getMessage() for r in caplog.records]
    assert len(messages) == 2 and all(r.exc_info for r in caplog.records)


def test_live_webcam_sizes_and_controls(monkeypatch, capsys):
    seen = []
    monkeypatch.setattr(LiveApp, "run", lambda self, stop=None: seen.append(self.cameras))  # no cameras
    base = ["live", "--events", "none", "--control-port", "0", "--no-calibration", "--side", "v4l2:/dev/video0"]
    assert main(base) == 0
    assert main([*base, "--side-size", "1280x720", "--front", "listen:5800"]) == 0
    assert [c.size for c in seen[0]] == [(1920, 1080)]
    assert seen[1][0].size == (1280, 720) and seen[1][1].spot == (0.5, 0.87)
    front = ["--front", "v4l2:/dev/video2", "--front-size", "1920x1200", "--front-controls", "gain=35"]
    assert main([*base, *front, "--clip-bitrate", "5000000"]) == 0
    cam = seen[2][1]
    assert (cam.source, cam.size, cam.controls, cam.clip_bitrate) == (
        "v4l2:/dev/video2", (1920, 1200), {"gain": "35"}, 5_000_000)  # fmt: skip
    with pytest.raises(SystemExit):
        main([*base, "--side-size", "1280"])
    assert "WxH" in capsys.readouterr().err
