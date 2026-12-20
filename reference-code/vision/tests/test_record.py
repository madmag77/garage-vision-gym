import json
from datetime import UTC, datetime
from pathlib import Path

import cv2
import numpy as np
import pytest

from gymvision.cli import main
from gymvision.live.frames import Frame
from gymvision.live.record import Recorder, iter_recording, load_timestamps
from gymvision.live.sources import ReplayAnchor, ReplaySource, open_source, replay_anchor

from h264 import encode_h264, frame_packets, gray_images


def make_avi(path, n=30, size=(64, 48), fps=30.0):
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"MJPG"), fps, size)
    for i in range(n):
        writer.write(np.full((size[1], size[0], 3), (8 * i) % 256, np.uint8))
    writer.release()
    return path


def test_frames_recording_round_trip(tmp_path):
    with Recorder(tmp_path, "side", source="v4l2:/dev/video0") as rec:
        for i in range(10):
            rec.write_frame(Frame(100.0 + i / 30, np.full((96, 64, 3), 20 * i, np.uint8), i))
    meta = json.loads((tmp_path / "side.meta.json").read_text())
    assert meta["kind"] == "frames" and meta["frames"] == 10 and meta["file"] == "side.avi"
    frames = list(iter_recording(tmp_path, "side"))
    assert [f.seq for f in frames] == list(range(10))
    assert frames[4].t == pytest.approx(100.0 + 4 / 30)
    assert frames[4].image.shape == (96, 64, 3) and frames[4].image.mean() == pytest.approx(80, abs=4)


def test_packets_recording_starts_at_a_keyframe_and_applies_the_rotation_on_reading(tmp_path):
    packets = frame_packets(encode_h264(gray_images(20), gop=5))
    with Recorder(tmp_path, "front", rotate=90, kind="packets") as rec:
        for p in packets[2:]:
            rec.write_packet(p)
    assert rec.skipped == 3  # 2, 3, 4 come before the keyframe at 5
    stamps = load_timestamps(tmp_path / "front.ts.jsonl")
    assert [s["seq"] for s in stamps] == list(range(5, 20))
    frames = list(iter_recording(tmp_path, "front"))
    assert len(frames) == 15 and frames[0].seq == 5
    assert frames[0].image.shape == (64, 48, 3)  # 64x48 landscape rotated to portrait
    assert frames[0].t == pytest.approx(packets[5].timestamp_ns / 1e9)


def test_a_recording_is_never_overwritten(tmp_path):
    Recorder(tmp_path, "side").close()
    with pytest.raises(FileExistsError):
        Recorder(tmp_path, "side")


def test_rec_source_replays_with_the_recorded_times(tmp_path):
    with Recorder(tmp_path, "side") as rec:
        for i in range(5):
            rec.write_frame(Frame(100.0 + 0.05 * i, np.zeros((32, 32, 3), np.uint8), i))
    src = open_source(f"rec:{tmp_path}:side")
    assert isinstance(src, ReplaySource) and src.timestamps == pytest.approx([100.0 + 0.05 * i for i in range(5)])


def _record_two(side_dir, front_dir, front_delay=0.450, n=20):
    img = np.zeros((48, 64, 3), np.uint8)
    for directory, cam, t0 in ((side_dir, "side", 1000.0), (front_dir, "front", 1000.0 + front_delay)):
        with Recorder(directory, cam, "x") as rec:
            for i in range(n):
                rec.write_frame(Frame(t0 + i / 30, img, i))


@pytest.mark.parametrize("same_dir", [True, False])
def test_two_recordings_replay_with_their_recorded_offset_whenever_each_starts(tmp_path, same_dir):
    import time

    side_dir, front_dir = (tmp_path, tmp_path) if same_dir else (tmp_path / "a", tmp_path / "b")
    _record_two(side_dir, front_dir)  # the front camera's first frame came 450 ms after the side's
    specs = [f"rec:{side_dir}:side", f"rec:{front_dir}:front"]
    anchor = replay_anchor(specs, wall=time.time() - 60.0)  # a shared epoch (the coordinator's start)
    assert anchor.recorded == pytest.approx(1000.0)
    side = iter(open_source(specs[0], anchor=anchor))
    s0, s1 = next(side), next(side)
    time.sleep(0.3)  # the front camera process starts later
    front = iter(open_source(specs[1], anchor=anchor))
    f0 = next(front)
    assert s0.t == pytest.approx(anchor.wall, abs=1e-6)
    assert f0.t - s0.t == pytest.approx(0.450, abs=1e-6)
    assert s1.t - s0.t == pytest.approx(1 / 30, abs=1e-6)


def test_an_anchored_replay_ignores_when_it_starts_iterating(tmp_path):
    stamps = [50.0 + 0.1 * i for i in range(5)]
    times = []
    for start in (2000.0, 2003.7):  # seconds of skew between two camera processes starting
        clock = _Clock(start)
        src = ReplaySource(make_avi(tmp_path / "a.avi", n=5), timestamps=stamps, clock=clock, sleep=clock.sleep,
                           anchor=ReplayAnchor(wall=2001.0, recorded=49.5))  # fmt: skip
        times.append([f.t for f in src])
    assert times[0] == times[1] == pytest.approx([2001.5 + 0.1 * i for i in range(5)])


class _Clock:
    def __init__(self, t):
        self.t = t

    def __call__(self):
        return self.t

    def sleep(self, seconds):
        self.t += max(0.0, seconds)


def test_record_command_keeps_two_replayed_cameras_offset(tmp_path):
    _record_two(tmp_path / "in", tmp_path / "in", n=10)
    out = tmp_path / "out"
    args = ["record", "--side", f"rec:{tmp_path / 'in'}:side", "--front", f"rec:{tmp_path / 'in'}:front"]
    assert main([*args, "--seconds", "1.2", "-o", str(out)]) == 0
    side, front = (json.loads((out / f"{cam}.meta.json").read_text()) for cam in ("side", "front"))
    assert front["t_first"] - side["t_first"] == pytest.approx(0.450, abs=1e-3)


def test_record_command_records_a_replayed_file(tmp_path, capsys):
    video = make_avi(tmp_path / "in.avi", n=30)
    out = tmp_path / "rec"
    assert main(["record", "--side", f"file:{video}", "--side-rotate", "0", "--seconds", "0.4", "-o", str(out)]) == 0
    meta = json.loads((out / "side.meta.json").read_text())
    assert 6 <= meta["frames"] <= 14
    assert "side:" in capsys.readouterr().out


def test_record_defaults_to_a_new_timestamped_directory_under_the_recordings_root(tmp_path, monkeypatch):
    from gymvision.live.record import DEFAULT_RECORDINGS, recording_dir

    now = datetime(2026, 11, 17, 18, 5, 9, tzinfo=UTC)
    assert recording_dir(None, env={}, now=now) == DEFAULT_RECORDINGS / "20261117T180509Z"
    assert DEFAULT_RECORDINGS == Path("/data/gym-app/recordings")  # the box's HDD, not the shared NVMe
    assert recording_dir(None, env={"GYM_RECORDINGS": str(tmp_path)}, now=now) == tmp_path / "20261117T180509Z"

    monkeypatch.setenv("GYM_RECORDINGS", str(tmp_path / "recs"))
    video = make_avi(tmp_path / "in.avi", n=10)
    assert main(["record", "--side", f"file:{video}", "--side-rotate", "0", "--seconds", "0.2"]) == 0
    (made,) = (tmp_path / "recs").iterdir()
    assert (made / "side.meta.json").exists()


def test_record_refuses_a_relative_path_or_one_inside_a_git_work_tree(tmp_path, monkeypatch, capsys):
    from gymvision.live.record import recording_dir

    with pytest.raises(ValueError, match="absolute"):
        recording_dir(Path("rec/today"))
    with pytest.raises(ValueError, match="absolute"):
        recording_dir(None, env={"GYM_RECORDINGS": "recs"})
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    with pytest.raises(ValueError, match="git work tree"):
        recording_dir(repo / "vision" / "rec")  # not created yet: its existing parent is in the repo
    assert recording_dir(repo / "rec", force=True) == repo / "rec"

    video = make_avi(tmp_path / "in.avi", n=10)
    argv = ["record", "--side", f"file:{video}", "--side-rotate", "0", "--seconds", "0.2", "-o"]
    assert main([*argv, str(repo / "rec")]) == 2
    assert "git work tree" in capsys.readouterr().err and not (repo / "rec").exists()
    assert main([*argv, str(repo / "rec"), "--force"]) == 0
    monkeypatch.chdir(tmp_path)
    assert main([*argv, "relative"]) == 2


def test_timestamps_are_on_disk_as_each_frame_is_recorded(tmp_path):
    with Recorder(tmp_path, "side") as rec:
        rec.write_frame(Frame(100.0, np.zeros((32, 32, 3), np.uint8), 0))
        assert load_timestamps(tmp_path / "side.ts.jsonl") == [{"seq": 0, "t": 100.0}]


@pytest.mark.parametrize("signame", ["SIGTERM", "SIGHUP"])
def test_record_stops_cleanly_on_a_termination_signal(tmp_path, signame):
    import signal
    import subprocess
    import sys
    import time

    video = make_avi(tmp_path / "in.avi", n=300)  # 10 s at 30 fps
    out = tmp_path / "rec"
    argv = ["record", "--side", f"file:{video}", "--side-rotate", "0", "--seconds", "60", "-o", str(out)]
    code = f"import sys; from gymvision.cli import main; sys.exit(main({argv!r}))"
    proc = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        deadline = time.monotonic() + 30.0
        ts = out / "side.ts.jsonl"
        while not (ts.exists() and len(ts.read_text().splitlines()) >= 5):  # recording: flushed per line
            assert proc.poll() is None and time.monotonic() < deadline, proc.stderr.read() if proc.poll() else ""
            time.sleep(0.05)
        proc.send_signal(getattr(signal, signame))
        stdout, stderr = proc.communicate(timeout=20.0)
    finally:
        proc.kill()
    assert proc.returncode == 0, stderr
    meta = json.loads((out / "side.meta.json").read_text())
    assert 5 <= meta["frames"] < 300 and "side:" in stdout
    assert len(list(iter_recording(out, "side"))) == meta["frames"]  # the video was closed properly


def test_record_opens_each_webcam_at_its_size_with_its_controls(tmp_path, monkeypatch):
    from gymvision.live import cli as live_cli

    video = make_avi(tmp_path / "in.avi", n=30)
    opened = []

    def spy(spec, *args, **kw):
        opened.append((kw.get("size"), kw.get("controls")))
        return open_source(spec, *args, **kw)

    monkeypatch.setattr(live_cli, "open_source", spy)
    argv = [
        "record",
        "--side",
        f"file:{video}",
        "--side-size",
        "1280x720",
        "--seconds",
        "0.1",
        "--side-controls",
        "gain=255",
    ]
    argv += ["--front", f"file:{video}", "--front-size", "1920x1200", "--front-controls", "gain=35"]
    argv += ["-o", str(tmp_path / "r")]
    assert main(argv) == 0
    assert opened == [((1280, 720), {"gain": "255"}), ((1920, 1200), {"gain": "35"})]


def test_record_can_wait_for_every_camera_and_count_down_before_timing(tmp_path, capsys):
    video = make_avi(tmp_path / "in.avi", n=60)
    out = tmp_path / "rec"
    argv = ["record", "--side", f"file:{video}", "--side-rotate", "0", "--seconds", "0.3", "-o", str(out)]
    assert main([*argv, "--wait-for-cameras", "10", "--countdown", "1"]) == 0
    printed = capsys.readouterr().out
    assert printed.index("waiting up to 10 s for side") < printed.index("starts in 1 s") < printed.index("RECORDING")
    assert "RECORDING for 0.3 s" in printed and "record: done" in printed
    meta = json.loads((out / "side.meta.json").read_text())
    assert meta["frames"] >= 30  # the countdown's second is recorded too: timing starts after it


def test_record_gives_up_on_a_camera_that_never_delivers(tmp_path, capsys):
    video = make_avi(tmp_path / "in.avi", n=60)
    out = tmp_path / "rec"
    argv = ["record", "--side", f"file:{video}", "--side-rotate", "0", "--front", "listen:127.0.0.1:0"]
    assert main([*argv, "--seconds", "30", "--wait-for-cameras", "0.5", "-o", str(out)]) == 1
    captured = capsys.readouterr()
    assert "no frames from front" in captured.err and "RECORDING" not in captured.out
    assert json.loads((out / "front.meta.json").read_text())["frames"] == 0  # closed properly all the same
