import os
import threading
import time

import cv2
import numpy as np
import pytest

import gymvision.bench as bench
from gymvision.bench import (
    StreamJob,
    StreamStats,
    VramMonitor,
    _stream_worker,
    describe_input,
    meets_target,
    parse_memory_used,
    query_vram_mb,
    run_benchmark,
    summarize,
    vram_report,
)

PROVIDERS = {"det": ["CUDAExecutionProvider"], "pose": ["CUDAExecutionProvider"]}


def make_video(path, n=6, size=(64, 48), fps=30.0):
    w, h = size
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"MJPG"), fps, (w, h))
    for i in range(n):
        writer.write(np.full((h, w, 3), i * 20, np.uint8))
    writer.release()
    return path


class FakeEstimator:
    providers = PROVIDERS

    def __init__(self, latency=0.0, log=None, shapes=None):
        self.latency = latency
        self.log = log
        self.shapes = shapes

    def __call__(self, frame):
        if self.log is not None:
            self.log.append("frame")
        if self.shapes is not None:
            self.shapes.append(frame.shape)
        if self.latency:
            time.sleep(self.latency)
        return np.zeros((0, 26, 2)), np.zeros((0, 26))


class FakeFactory:
    """Picklable, so it also works inside the spawned bench workers."""

    def __init__(self, latency=0.0, fail=False, hard_exit=None, log=None, shapes=None):
        self.latency, self.fail, self.hard_exit, self.log, self.shapes = latency, fail, hard_exit, log, shapes

    def __call__(self):
        if self.hard_exit is not None:
            os._exit(self.hard_exit)
        if self.fail:
            raise ValueError("model load failed")
        return FakeEstimator(self.latency, self.log, self.shapes)


class ListQueue:
    def __init__(self):
        self.items = []

    def put(self, item):
        self.items.append(item)


class RecordingBarrier:
    def __init__(self, log):
        self.log = log
        self.aborted = False

    def wait(self, timeout=None):
        self.log.append("barrier")

    def abort(self):
        self.aborted = True


def _job(video, **kw):
    kw.setdefault("seconds", 0.3)
    kw.setdefault("warmup", 2)
    return StreamJob(str(video), **kw)


def test_summarize():
    s = summarize(0, [0.01] * 95 + [0.2] * 5, wall_seconds=10.0, late_frames=5)
    assert s.frames == 100
    assert s.fps == pytest.approx(10.0)
    assert s.p50_ms == pytest.approx(10.0)
    assert s.p95_ms == pytest.approx(19.5)
    assert s.late_frames == 5


def test_summarize_empty():
    s = summarize(1, [], wall_seconds=0.0, late_frames=0)
    assert (s.frames, s.fps, s.p50_ms, s.p95_ms) == (0, 0.0, 0.0, 0.0)


def test_meets_target():
    good = StreamStats(stream=0, frames=900, wall_seconds=30.0, fps=29.9, p50_ms=20.0, p95_ms=40.0, late_frames=0)
    slow = StreamStats(stream=1, frames=800, wall_seconds=30.0, fps=26.6, p50_ms=20.0, p95_ms=40.0, late_frames=90)
    laggy = StreamStats(stream=2, frames=900, wall_seconds=30.0, fps=29.9, p50_ms=60.0, p95_ms=140.0, late_frames=50)
    assert meets_target(good, source_fps=30.0)
    assert not meets_target(slow, source_fps=30.0)
    assert not meets_target(laggy, source_fps=30.0)


def test_summarize_keeps_active_providers():
    providers = {"det": ["CUDAExecutionProvider", "CPUExecutionProvider"], "pose": ["CUDAExecutionProvider"]}
    s = summarize(0, [0.01], wall_seconds=1.0, late_frames=0, providers=providers)
    assert s.providers == providers
    assert summarize(0, [], wall_seconds=0.0, late_frames=0, providers=providers).providers == providers


def test_worker_waits_for_the_others_after_warmup_and_before_timing(tmp_path):
    log, queue = [], ListQueue()
    barrier = RecordingBarrier(log)
    _stream_worker(0, _job(make_video(tmp_path / "clip.avi"), seconds=0.1), FakeFactory(log=log), barrier, queue)
    ((stream, stats),) = queue.items
    assert stream == 0 and isinstance(stats, StreamStats)
    assert log[:3] == ["frame", "frame", "barrier"]  # 2 warm-up frames, then the barrier
    assert log.count("barrier") == 1
    assert log[3:] == ["frame"] * stats.frames  # every timed frame comes after it
    assert stats.providers == PROVIDERS


class WarmupEstimator(FakeEstimator):
    def warmup(self, frame):
        self.log.append(("warmup", frame.shape))


class WarmupFactory(FakeFactory):
    def __call__(self):
        return WarmupEstimator(log=self.log)


def test_worker_warms_up_an_estimator_that_supports_it(tmp_path):
    log, queue = [], ListQueue()
    video = make_video(tmp_path / "clip.avi", size=(64, 48))
    _stream_worker(0, _job(video, seconds=0.1), WarmupFactory(log=log), RecordingBarrier(log), queue)
    ((_, stats),) = queue.items
    assert isinstance(stats, StreamStats), stats
    assert log[:4] == [("warmup", (48, 64, 3)), "frame", "frame", "barrier"]  # before the warm-up frames
    assert log.count(("warmup", (48, 64, 3))) == 1


def test_worker_sends_traceback_text_and_aborts_the_barrier(tmp_path):
    log, queue = [], ListQueue()
    barrier = RecordingBarrier(log)
    _stream_worker(3, _job(make_video(tmp_path / "clip.avi")), FakeFactory(fail=True), barrier, queue)
    ((stream, text),) = queue.items
    assert stream == 3
    assert isinstance(text, str)
    assert "Traceback" in text and "ValueError: model load failed" in text
    assert barrier.aborted
    assert log == []  # never reached the barrier


def test_a_failing_stream_does_not_deadlock_the_others(tmp_path):
    video = make_video(tmp_path / "clip.avi")
    barrier = threading.Barrier(2)
    queue = ListQueue()
    job = _job(video, barrier_timeout=30.0)
    threads = [
        threading.Thread(target=_stream_worker, args=(0, job, FakeFactory(fail=True), barrier, queue)),
        threading.Thread(target=_stream_worker, args=(1, job, FakeFactory(), barrier, queue)),
    ]
    start = time.monotonic()
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10.0)
    assert time.monotonic() - start < 5.0  # nowhere near the 30 s barrier timeout
    messages = dict(queue.items)
    assert "ValueError: model load failed" in messages[0]
    assert "BrokenBarrierError" in messages[1]


def test_run_benchmark_runs_every_stream(tmp_path):
    video = make_video(tmp_path / "clip.avi")
    stats = run_benchmark(video, streams=2, seconds=0.3, estimator_factory=FakeFactory(), warmup=1, poll=0.1)
    assert [s.stream for s in stats] == [0, 1]
    assert all(s.frames > 0 for s in stats)
    assert all(s.providers == PROVIDERS for s in stats)


def test_run_benchmark_reports_the_worker_traceback(tmp_path):
    video = make_video(tmp_path / "clip.avi")
    with pytest.raises(RuntimeError, match="ValueError: model load failed"):
        run_benchmark(video, streams=2, seconds=0.3, estimator_factory=FakeFactory(fail=True), warmup=1, poll=0.1)


def test_run_benchmark_survives_a_hard_killed_worker(tmp_path):
    video = make_video(tmp_path / "clip.avi")
    start = time.monotonic()
    with pytest.raises(RuntimeError, match="exit code 3"):
        run_benchmark(video, streams=1, seconds=0.3, estimator_factory=FakeFactory(hard_exit=3), warmup=1, poll=0.1)
    assert time.monotonic() - start < 20.0


def _run_one(video, factory, **kw):
    queue = ListQueue()
    _stream_worker(0, _job(video, **kw), factory, RecordingBarrier([]), queue)
    ((_, stats),) = queue.items
    assert isinstance(stats, StreamStats), stats
    return stats


def test_worker_paces_at_the_requested_fps(tmp_path):
    video = make_video(tmp_path / "clip.avi", fps=30.0)
    start = time.perf_counter()
    stats = _run_one(video, FakeFactory(), fps=20.0, seconds=0.3)
    assert time.perf_counter() - start >= 0.25  # frames are due every 50 ms: 0, 50, ..., 250 ms
    assert stats.frames == 6
    assert stats.fps == pytest.approx(20.0, rel=0.02)
    assert stats.late_frames == 0
    assert meets_target(stats, 20.0)


def test_worker_latency_counts_from_when_the_frame_was_due(tmp_path):
    stats = _run_one(make_video(tmp_path / "clip.avi"), FakeFactory(latency=0.02), fps=20.0, seconds=0.3)
    assert 20.0 <= stats.p50_ms < 45.0
    assert stats.late_frames == 0


def test_worker_that_cannot_keep_up_misses_the_target(tmp_path):
    stats = _run_one(make_video(tmp_path / "clip.avi"), FakeFactory(latency=0.08), fps=20.0, seconds=0.3)
    assert stats.fps < 0.98 * 20.0
    assert stats.late_frames > 0
    assert stats.p95_ms > 80.0
    assert not meets_target(stats, 20.0)


def test_a_hopelessly_slow_worker_stops_at_twice_the_window(tmp_path):
    start = time.perf_counter()
    stats = _run_one(make_video(tmp_path / "clip.avi"), FakeFactory(latency=0.15), fps=20.0, seconds=0.2, warmup=0)
    assert time.perf_counter() - start < 0.55  # all 4 due frames would take 0.6 s
    assert stats.frames < 4
    assert not meets_target(stats, 20.0)


def test_worker_without_realtime_runs_flat_out(tmp_path):
    stats = _run_one(make_video(tmp_path / "clip.avi"), FakeFactory(), fps=20.0, seconds=0.1, realtime=False)
    assert stats.fps > 100.0


def test_worker_prepares_frames_like_extract(tmp_path):
    shapes = []
    _run_one(make_video(tmp_path / "clip.avi"), FakeFactory(shapes=shapes), rotate=90, max_side=32, seconds=0.05)
    assert set(shapes) == {(32, 24, 3)}


def test_describe_input(tmp_path):
    video = make_video(tmp_path / "clip.avi", size=(64, 48), fps=24.0)
    text = describe_input(video, rotate=90, max_side=32, fps=30.0)
    assert "source 64x48 @ 24.0 fps" in text
    assert "processing 24x32 @ 30.0 fps" in text
    assert "mode balanced, detector every frame" in text


def test_describe_input_shows_mode_and_det_every(tmp_path):
    video = make_video(tmp_path / "clip.avi")
    text = describe_input(video, rotate=0, max_side=None, fps=30.0, mode="lightweight", det_every=4)
    assert "mode lightweight, detector every 4 frames" in text


def test_rtmlib_estimator_passes_det_every(monkeypatch):
    import gymvision.pose as pose

    calls = []
    monkeypatch.setattr(pose, "RtmlibEstimator", lambda **kw: calls.append(kw) or "estimator")
    assert bench.rtmlib_estimator(mode="lightweight", device="cpu", det_every=3) == "estimator"
    assert calls == [{"mode": "lightweight", "device": "cpu", "det_every": 3}]


def test_run_benchmark_builds_the_default_estimator_with_det_every(tmp_path, monkeypatch):
    built = []

    def factory_for(mode, device, det_every):
        built.append((mode, device, det_every))
        return FakeFactory()  # picklable, unlike a monkeypatched module function

    monkeypatch.setattr(bench, "default_estimator_factory", factory_for)
    monkeypatch.setattr(bench, "prefetch_models", lambda mode: [])  # rtmlib is GPU-image only
    video = make_video(tmp_path / "clip.avi")
    run_benchmark(video, streams=1, seconds=0.1, mode="lightweight", device="cpu", det_every=5, warmup=1, poll=0.1)
    assert built == [("lightweight", "cpu", 5)]


def test_default_estimator_factory_is_picklable_and_passes_everything(monkeypatch):
    import pickle

    import gymvision.pose as pose

    factory = pickle.loads(pickle.dumps(bench.default_estimator_factory("balanced", "cuda", 2)))
    calls = []
    monkeypatch.setattr(pose, "RtmlibEstimator", lambda **kw: calls.append(kw))
    factory()
    assert calls == [{"mode": "balanced", "device": "cuda", "det_every": 2}]


def test_parse_memory_used():
    assert parse_memory_used("1234\n") == 1234
    assert parse_memory_used(" 100\n200 \n") == 300  # one line per GPU
    assert parse_memory_used("[N/A]\n") is None
    assert parse_memory_used("") is None


def test_query_vram_skips_without_nvidia_smi(monkeypatch):
    monkeypatch.setattr(bench.shutil, "which", lambda name: None)
    assert query_vram_mb() is None


def test_query_vram_runs_nvidia_smi(monkeypatch):
    calls = []

    class Done:
        stdout = "2048\n"

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        return Done()

    monkeypatch.setattr(bench.shutil, "which", lambda name: "/usr/bin/nvidia-smi")
    monkeypatch.setattr(bench.subprocess, "run", fake_run)
    assert query_vram_mb() == 2048
    assert "--query-gpu=memory.used" in calls[0]
    assert "--format=csv,noheader,nounits" in calls[0]


def test_vram_monitor_tracks_the_peak():
    samples = iter([1000, 1500, 4200, 2500])

    def query():
        return next(samples, 1200)

    with VramMonitor(interval=0.01, query=query) as vram:
        time.sleep(0.1)
    assert vram.before == 1000
    assert vram.peak == 4200
    assert vram.delta_mb == 3200


def test_vram_monitor_is_silent_without_nvidia_smi():
    with VramMonitor(interval=0.01, query=lambda: None) as vram:
        pass
    assert vram.before is None and vram.delta_mb is None


def test_vram_report():
    line, over = vram_report(1000, 3500)
    assert "+2500 MiB" in line and "3072 MiB" in line
    assert not over
    line, over = vram_report(1000, 4200, budget_mb=3072)
    assert "+3200 MiB" in line
    assert over


class _NoFpsCapture:
    """A real capture whose metadata has no fps, like some phone exports."""

    def __init__(self, *args):
        self._cap = _REAL_CAPTURE(*args)

    def get(self, prop):
        return 0.0 if prop == cv2.CAP_PROP_FPS else self._cap.get(prop)

    def __getattr__(self, name):
        return getattr(self._cap, name)


_REAL_CAPTURE = cv2.VideoCapture


def test_looping_over_a_file_without_fps_warns_once(tmp_path, monkeypatch, capsys):
    video = make_video(tmp_path / "clip.avi", n=6)
    monkeypatch.setattr(cv2, "VideoCapture", _NoFpsCapture)
    frames = bench._looped_frames(video, rotate=0, max_side=None)
    assert len([next(frames) for _ in range(20)]) == 20  # four passes over the file
    assert capsys.readouterr().err.count("no usable fps") == 1
