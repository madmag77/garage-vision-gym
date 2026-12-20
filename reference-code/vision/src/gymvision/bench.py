"""Throughput benchmark: N camera-like streams, one process each, decode + pose at real-time pace."""

from __future__ import annotations

import contextlib
import functools
import io
import itertools
import math
import multiprocessing as mp
import queue as queue_mod
import shutil
import subprocess
import threading
import time
import traceback
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from gymvision.models import prefetch_models
from gymvision.pose import PoseEstimator
from gymvision.video import iter_frames, prepare_frame, video_fps

MIN_FPS_RATIO = 0.98
MAX_P95_MS = 100.0
VRAM_BUDGET_MB = 3072  # the box also trains models; pose gets 2-3 GB
VRAM_POLL_SECONDS = 0.5


@dataclass(frozen=True)
class StreamStats:
    stream: int
    frames: int
    wall_seconds: float
    fps: float
    p50_ms: float
    p95_ms: float
    late_frames: int  # finished more than one frame period after they were due
    providers: dict[str, list[str]] = field(default_factory=dict)  # active ORT providers per model


def summarize(
    stream: int,
    latencies_s: list[float],
    wall_seconds: float,
    late_frames: int,
    providers: dict[str, list[str]] | None = None,
) -> StreamStats:
    providers = dict(providers or {})
    if not latencies_s:
        return StreamStats(stream, 0, wall_seconds, 0.0, 0.0, 0.0, late_frames, providers)
    lat_ms = np.asarray(latencies_s) * 1000.0
    return StreamStats(
        stream=stream,
        frames=len(latencies_s),
        wall_seconds=wall_seconds,
        fps=len(latencies_s) / wall_seconds if wall_seconds > 0 else 0.0,
        p50_ms=float(np.percentile(lat_ms, 50)),
        p95_ms=float(np.percentile(lat_ms, 95)),
        late_frames=late_frames,
        providers=providers,
    )


def meets_target(stats: StreamStats, source_fps: float, max_p95_ms: float = MAX_P95_MS) -> bool:
    return stats.fps >= MIN_FPS_RATIO * source_fps and stats.p95_ms <= max_p95_ms


def format_providers(providers: dict[str, list[str]]) -> str:
    """{'det': ['CUDAExecutionProvider', 'CPUExecutionProvider']} -> 'det=CUDA,CPU'."""
    if not providers:
        return "providers unknown"
    return " ".join(
        f"{name}={','.join(p.removesuffix('ExecutionProvider') for p in active)}" for name, active in providers.items()
    )


def _looped_frames(video: Path, rotate: int, max_side: int | None) -> Iterator[np.ndarray]:
    """Frames prepared exactly like `extract` does, looping over the file forever.

    Only the first pass may warn about the file (no fps in its metadata); later passes reopen it quietly.
    """
    for n_pass in itertools.count():
        frames = iter_frames(video)
        if n_pass:  # the file is opened, and its fps checked, on the first next()
            with contextlib.redirect_stderr(io.StringIO()):
                first = next(frames, None)
            frames = itertools.chain([] if first is None else [first], frames)
        produced = 0
        for _, frame in frames:
            produced += 1
            yield prepare_frame(frame, rotate, max_side)
        if produced == 0:
            raise ValueError(f"video has no frames: {video}")


def describe_input(
    video: str | Path,
    rotate: int,
    max_side: int | None,
    fps: float,
    mode: str = "balanced",
    det_every: int = 1,
) -> str:
    """Header line: what the file is, what the streams actually process, and the pose settings."""
    first = next(iter_frames(video), None)
    if first is None:
        raise ValueError(f"video has no frames: {video}")
    raw = first[1]
    out = prepare_frame(raw, rotate, max_side)
    detector = "every frame" if det_every == 1 else f"every {det_every} frames"
    return (
        f"source {raw.shape[1]}x{raw.shape[0]} @ {video_fps(video):.1f} fps -> "
        f"processing {out.shape[1]}x{out.shape[0]} @ {fps:.1f} fps (rotate {rotate}, max side {max_side or 'none'}); "
        f"mode {mode}, detector {detector}"
    )


def rtmlib_estimator(mode: str = "balanced", device: str = "cuda", det_every: int = 1) -> PoseEstimator:
    from gymvision.pose import RtmlibEstimator

    return RtmlibEstimator(mode=mode, device=device, det_every=det_every)


def default_estimator_factory(mode: str, device: str, det_every: int) -> Callable[[], PoseEstimator]:
    """Picklable factory a bench worker calls to build its own rtmlib estimator."""
    return functools.partial(rtmlib_estimator, mode=mode, device=device, det_every=det_every)


@dataclass(frozen=True)
class StreamJob:
    """What every stream worker does (picklable: it crosses into spawned processes)."""

    video: str
    seconds: float
    fps: float = 30.0  # stream rate: frames are due every 1/fps seconds, and the gate is judged at it
    realtime: bool = True
    rotate: int = 0
    max_side: int | None = 1920
    warmup: int = 10  # frames: model load, CUDA graphs, allocator
    barrier_timeout: float = 600.0  # first run downloads models


def _stream_worker(
    stream: int,
    job: StreamJob,
    estimator_factory: Callable[[], PoseEstimator],
    barrier,
    queue,
) -> None:
    """Set up, wait for every other stream at `barrier`, then time decode + pose; result or traceback to `queue`."""
    try:
        estimator = estimator_factory()
        frames = _looped_frames(Path(job.video), job.rotate, job.max_side)
        warmup = getattr(estimator, "warmup", None)
        if warmup is not None:  # first-call setup for every model, even if the warm-up frames show nobody
            warmup(next(frames))
        for _ in range(job.warmup):
            estimator(next(frames))
        barrier.wait(timeout=job.barrier_timeout)  # all streams start timing together and contend for the GPU
        period = 1.0 / job.fps
        n_due = max(1, math.ceil(job.seconds * job.fps - 1e-9))  # realtime: the frames due inside the window
        latencies: list[float] = []
        late = 0
        index = 0
        t0 = time.perf_counter()
        # realtime: every frame due inside the window, but give up on a stream that has fallen hopelessly behind
        # (it misses either way) so a slow run cannot outlast the parent's timeout
        limit = 2 * job.seconds if job.realtime else job.seconds
        while (not job.realtime or index < n_due) and time.perf_counter() - t0 < limit:
            due = t0 + index * period
            now = time.perf_counter()
            if job.realtime and now < due:
                time.sleep(due - now)
            frame = next(frames)  # decode + prepare count towards latency, like a camera frame arriving
            start = due if job.realtime else time.perf_counter()
            estimator(frame)
            done = time.perf_counter()
            latencies.append(done - start)
            if job.realtime and done - due > period:
                late += 1
            index += 1
        wall = time.perf_counter() - t0
        if job.realtime:  # a stream that keeps up spans exactly n periods; falling behind stretches it
            wall = max(wall, n_due * period)
        providers = getattr(estimator, "providers", {})
        queue.put((stream, summarize(stream, latencies, wall, late, providers)))
    except BaseException:  # report to the parent instead of dying silently, and release the other streams
        barrier.abort()
        queue.put((stream, traceback.format_exc()))


def _collect(procs, queue, barrier, deadline: float, poll: float) -> tuple[dict[int, StreamStats], dict[int, str]]:
    """Gather one message per worker; a worker that died without one is reported by its exit code."""
    results: dict[int, StreamStats] = {}
    errors: dict[int, str] = {}
    while len(results) + len(errors) < len(procs):
        try:
            stream, payload = queue.get(timeout=poll)
        except queue_mod.Empty:
            dead = [i for i, p in enumerate(procs) if p.exitcode is not None and i not in results and i not in errors]
            if dead:
                try:  # a worker that exited cleanly flushed its message first; pick it up before blaming it
                    stream, payload = queue.get(timeout=poll)
                except queue_mod.Empty:
                    barrier.abort()
                    for i in dead:
                        errors[i] = f"stream {i} worker died without reporting (exit code {procs[i].exitcode})"
                    continue
            elif time.monotonic() > deadline:
                barrier.abort()
                for i in range(len(procs)):
                    if i not in results and i not in errors:
                        errors[i] = f"stream {i} did not report within the timeout"
                break
            else:
                continue
        if isinstance(payload, StreamStats):
            results[stream] = payload
        else:
            errors[stream] = str(payload)
    return results, errors


def run_benchmark(
    video: str | Path,
    streams: int = 2,
    seconds: float = 30.0,
    realtime: bool = True,
    mode: str = "balanced",
    device: str = "cuda",
    rotate: int = 0,
    fps: float = 30.0,
    max_side: int | None = 1920,
    det_every: int = 1,
    *,
    estimator_factory: Callable[[], PoseEstimator] | None = None,
    warmup: int = 10,
    setup_timeout: float = 600.0,
    poll: float = 0.5,
) -> list[StreamStats]:
    """One spawned process per stream; they all start timing together. Raises RuntimeError if any stream fails.

    `estimator_factory` must be picklable; by default it builds the rtmlib estimator for `mode`/`device`/`det_every`.
    """
    if estimator_factory is None:
        prefetch_models(mode)  # once, here: concurrent first downloads in the workers race (rtmlib checkpoints/tmp)
        estimator_factory = default_estimator_factory(mode, device, det_every)
    job = StreamJob(str(video), seconds, fps, realtime, rotate, max_side, warmup, setup_timeout)
    ctx = mp.get_context("spawn")
    queue = ctx.Queue()
    barrier = ctx.Barrier(streams)
    procs = [
        ctx.Process(target=_stream_worker, args=(i, job, estimator_factory, barrier, queue)) for i in range(streams)
    ]
    for p in procs:
        p.start()
    try:
        deadline = time.monotonic() + setup_timeout + 2 * seconds + 60.0
        results, errors = _collect(procs, queue, barrier, deadline, poll)
    finally:
        for p in procs:
            p.join(timeout=5.0)
            if p.is_alive():
                p.terminate()
                p.join()
    if errors:
        # root causes first; the other streams usually just saw the barrier break
        texts = sorted(errors.items(), key=lambda kv: ("BrokenBarrierError" in kv[1], kv[0]))
        raise RuntimeError("benchmark stream failed:\n" + "\n".join(f"--- stream {i}:\n{t}" for i, t in texts))
    return [results[i] for i in sorted(results)]


def parse_memory_used(text: str) -> int | None:
    """`nvidia-smi --query-gpu=memory.used --format=csv,noheader,nounits` output -> MiB summed over GPUs."""
    values = [int(line.strip()) for line in text.splitlines() if line.strip().isdigit()]
    return sum(values) if values else None


def query_vram_mb() -> int | None:
    """GPU memory in use right now (whole GPU, every process), or None if nvidia-smi is not available."""
    if shutil.which("nvidia-smi") is None:
        return None
    try:
        done = subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            timeout=5.0,
            check=True,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return parse_memory_used(done.stdout)


class VramMonitor:
    """Samples GPU memory before a run and polls its peak in a thread; does nothing without nvidia-smi.

    The delta is for the whole GPU, so anything else starting or stopping during the run shows up in it too.
    """

    def __init__(self, interval: float = VRAM_POLL_SECONDS, query: Callable[[], int | None] | None = None) -> None:
        self.interval = interval
        self._query = query if query is not None else query_vram_mb
        self.before: int | None = None
        self.peak: int | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def __enter__(self) -> VramMonitor:
        self.before = self.peak = self._query()
        if self.before is not None:
            self._thread = threading.Thread(target=self._poll, daemon=True)
            self._thread.start()
        return self

    def __exit__(self, *exc) -> None:
        if self._thread is not None:
            self._stop.set()
            self._thread.join()

    def _poll(self) -> None:
        while not self._stop.wait(self.interval):
            used = self._query()
            if used is not None and used > self.peak:
                self.peak = used

    @property
    def delta_mb(self) -> int | None:
        return None if self.before is None else self.peak - self.before


def vram_report(before_mb: int, peak_mb: int, budget_mb: int = VRAM_BUDGET_MB) -> tuple[str, bool]:
    """(report line, whether the run's extra VRAM went over the budget)."""
    delta = peak_mb - before_mb
    line = f"VRAM: {before_mb} MiB before, {peak_mb} MiB peak, +{delta} MiB during the run (budget {budget_mb} MiB)"
    return line, delta > budget_mb
