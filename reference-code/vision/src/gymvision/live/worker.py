"""One camera's process: capture thread -> latest frame -> pose (adaptive detector rate) -> main person -> out."""

from __future__ import annotations

import math
import queue
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field

import numpy as np

from gymvision.live.clips import ClipDone, ClipEncoderThread, Clipper, H264Encoder
from gymvision.live.detrate import DetRateController
from gymvision.live.frames import CaptureThread, Frame, LatestFrame, PoseFrame
from gymvision.live.preview import render_preview
from gymvision.live.record import Recorder
from gymvision.live.sources import DEFAULT_SIZE, ReplayAnchor, open_source
from gymvision.live.tracking import MainPersonTracker


@dataclass(frozen=True)
class PoseConfig:
    mode: str = "balanced"
    device: str = "cuda"
    det_min: int = 5
    det_max: int = 10
    up_ms: float = 90.0
    down_ms: float = 60.0


@dataclass(frozen=True)
class CameraConfig:
    name: str  # "side" | "front"
    source: str  # open_source spec
    rotate: int = 90
    spot: tuple[float, float] = (0.5, 0.7)  # lifting spot in the upright image (fractions), MainPersonTracker
    controls: dict[str, str] = field(default_factory=dict)
    size: tuple[int, int] = DEFAULT_SIZE  # capture size of a v4l2: source, before rotation (--side-size, --front-size)
    preview_fps: float = 10.0
    preview_height: int = 640
    record_dir: str | None = None  # LiveApp records each start into a new subdirectory of it
    loop: bool = False
    # A replay (rec:/file:) started together with the session's other replays: the recorded capture time that plays
    # when they start (replay_anchor(specs).recorded). None: the replay starts when its process does.
    replay_from: float | None = None
    replay_start: ReplayStart | None = None  # set by LiveApp at each start, for the cameras with replay_from
    clips_dir: str | None = None  # per-set clips root (M3); None: no clips
    clip_encoder: str = "auto"  # webcams: auto | h264_nvenc | libx264
    clip_bitrate: int = 8_000_000
    clips_min_free_gb: float = 2.0  # a record_start is refused (an error recording event) with less free space


@dataclass(frozen=True)
class ReplayStart:
    """Starts a session's replays together, after every camera process has loaded and warmed up its pose models.

    Model loading takes seconds and varies (CUDA, ONNX Runtime sessions, a GPU shared with training), so no fixed
    start delay is both short and safe: too short and the first frames are past due when a process gets to them
    (latest-frame-wins drops them); every process waits at `barrier` instead, the first one through sets `epoch`
    to now + lead_s, and all replay from that one wall-clock time, so the cameras keep their recorded offset. lead_s
    covers starting the capture threads. Made from the spawn context (LiveApp): it reaches the processes as a
    Process argument. A broken barrier (a process failed, or LiveApp stopped) leaves wait() returning None."""

    barrier: object  # multiprocessing Barrier, one party per synchronised camera
    epoch: object  # multiprocessing Value("d")
    lead_s: float = 0.5
    timeout_s: float = 60.0  # LiveApp aborts the barrier as soon as it sees a camera process die

    def wait(self) -> float | None:
        """The shared wall-clock start, once every camera is ready; None if the barrier broke."""
        try:
            if self.barrier.wait(self.timeout_s) == 0:
                self.epoch.value = time.time() + self.lead_s
            self.barrier.wait(self.timeout_s)  # everyone reads the epoch only after it is set
        except threading.BrokenBarrierError:
            return None
        return float(self.epoch.value)

    def abort(self) -> None:
        self.barrier.abort()


@dataclass(frozen=True)
class Preview:
    camera: str
    t: float
    jpeg: bytes


@dataclass(frozen=True)
class CameraHealth:
    camera: str
    t: float
    status: str  # starting | ok | no_frames | error | stopped
    fps: float = 0.0
    dropped: int = 0
    det_every: int = 0
    age_p50_ms: float | None = None
    age_p95_ms: float | None = None
    source: dict = field(default_factory=dict)
    message: str = ""


class CameraLoop:
    """Per-frame work of a camera process, separate from threads and processes so it can be tested."""

    def __init__(self, config: CameraConfig, pose: PoseConfig, estimator, clock: Callable[[], float] = time.time):
        self.config, self.estimator, self._clock = config, estimator, clock
        self.tracker = MainPersonTracker(spot=config.spot)
        self.detrate = DetRateController(pose.det_min, pose.det_max, up_ms=pose.up_ms, down_ms=pose.down_ms)
        estimator.det_every = self.detrate.n
        self._ages: deque[float] = deque(maxlen=150)
        self._times: deque[float] = deque(maxlen=150)
        self.frames = 0
        self.dropped = 0
        self._warm = False
        self._last_preview = -math.inf

    def warmup(self, image: np.ndarray) -> None:
        """ONNX Runtime's first-call setup now, not on the first frame with a person (once)."""
        if not self._warm:
            self.estimator.warmup(image)
            self._warm = True

    def process(self, frame: Frame, dropped: int = 0) -> list:
        self.warmup(frame.image)
        keypoints, scores = self.estimator(frame.image)
        h, w = frame.image.shape[:2]
        person = self.tracker.select(frame.t, keypoints, scores, w, h)
        done = self._clock()
        det_ran, det_every = self.estimator.last_detected, self.estimator.det_every
        age_ms = (done - frame.t) * 1000.0
        self.estimator.det_every = self.detrate.update(age_ms, dropped)
        self.frames += 1
        self.dropped += dropped
        self._ages.append(age_ms)
        self._times.append(frame.t)
        out: list = [PoseFrame(self.config.name, frame.seq, frame.t, done, person, w, h, det_ran, det_every, dropped)]
        if frame.t - self._last_preview >= 1.0 / self.config.preview_fps - 1e-6:
            self._last_preview = frame.t
            jpeg = render_preview(frame.image, person, self.config.preview_height)
            out.append(Preview(self.config.name, frame.t, jpeg))
        return out

    def health(self, status: str = "ok", message: str = "", source: dict | None = None) -> CameraHealth:
        times, ages = list(self._times), list(self._ages)
        span = times[-1] - times[0] if len(times) > 1 else 0.0
        fps = (len(times) - 1) / span if span > 0 else 0.0
        p50 = round(float(np.percentile(ages, 50)), 1) if ages else None
        p95 = round(float(np.percentile(ages, 95)), 1) if ages else None
        return CameraHealth(
            self.config.name, self._clock(), status, round(fps, 1), self.dropped, self.estimator.det_every, p50, p95,
            source or {}, message,
        )  # fmt: skip


def _source_stats(source) -> dict:
    stats = getattr(source, "stats", None)
    info = dict(stats()) if callable(stats) else {}
    error = getattr(source, "last_error", None)
    return {**info, "last_error": error} if error else info


def _apply_clip_command(clipper: Clipper | None, command: dict, out: Callable[[object], None], camera: str) -> None:
    if clipper is None:
        if command.get("command") == "record_start":
            out(ClipDone(camera, command["clip"], "error", message="clips are off (no --clips)"))
        return
    if command["command"] == "record_start":
        clipper.start(command["clip"], float(command["t_from"]))
    elif command["command"] == "record_stop":
        clipper.stop(command["clip"], float(command["t_to"]), bool(command.get("discard", False)))


def _drain_commands(commands, clipper, out, camera: str, wait: float = 0.0) -> None:
    while True:
        try:
            command = commands.get(timeout=wait) if wait > 0 else commands.get_nowait()
        except queue.Empty:
            return
        _apply_clip_command(clipper, command, out, camera)


def run_camera(
    config: CameraConfig,
    pose: PoseConfig,
    out: Callable[[object], None],
    stop,
    estimator=None,
    source_factory=open_source,
    clock: Callable[[], float] = time.time,
    health_seconds: float = 2.0,
    commands=None,
) -> None:
    """Capture, pose and track one camera until `stop` is set or the source ends; PoseFrame, Preview, CameraHealth
    and ClipDone items go to `out`. With record_dir, the raw stream is recorded too. With replay_from, the replay
    starts once the pose model is warm, at the shared ReplayStart time if there is one (see ReplayStart). With
    clips_dir, clip commands from `commands` (a queue of record_start / record_stop dicts) cut per-set clips: the
    Pi camera's packets as they arrive, a webcam's frames encoded to H.264."""
    try:  # everything up to the replay start: a failure must break the start barrier (below)
        packets = config.source.startswith("listen:")
        recorder = None
        if config.record_dir:
            recorder = Recorder(
                config.record_dir, config.name, config.source, rotate=config.rotate if packets else 0,
                kind="packets" if packets else "frames",
            )  # fmt: skip
        clipper = encoder = None
        if config.clips_dir:
            clipper = Clipper(config.clips_dir, config.name, out, rotate=config.rotate if packets else 0,
                              source=config.source, min_free_bytes=int(config.clips_min_free_gb * 1e9))  # fmt: skip
            if not packets:
                encoder = ClipEncoderThread(H264Encoder(config.clip_encoder, config.clip_bitrate), clipper)

        def on_packet(packet) -> None:
            if recorder is not None:
                recorder.write_packet(packet)
            if clipper is not None:
                clipper.feed(packet)

        def on_frame(frame) -> None:
            if recorder is not None:
                recorder.write_frame(frame)
            if encoder is not None:
                encoder.submit(frame)

        source = source_factory(
            config.source, config.rotate, controls=config.controls or None, loop=config.loop, size=config.size,
            on_packet=on_packet if packets and (recorder is not None or clipper is not None) else None,
        )  # fmt: skip
        if estimator is None:
            from gymvision.pose import RtmlibEstimator

            estimator = RtmlibEstimator(mode=pose.mode, device=pose.device, det_every=pose.det_min)
        loop = CameraLoop(config, pose, estimator, clock)
        if config.replay_from is not None:
            first = getattr(source, "first_image", None)
            image = first() if callable(first) else None
            if image is not None:
                loop.warmup(image)
            wall = config.replay_start.wait() if config.replay_start is not None else None
            if wall is None:  # no other replay to start with, or the start barrier broke
                wall = clock() + ReplayStart.lead_s
            source.anchor = ReplayAnchor(wall, config.replay_from)
    except BaseException:
        if config.replay_start is not None:
            config.replay_start.abort()  # the other cameras must not wait for this one
        raise
    mailbox = LatestFrame()
    wants_frames = not packets and (recorder is not None or encoder is not None)
    capture = CaptureThread(source, mailbox, on_frame=on_frame if wants_frames else None, name=f"capture-{config.name}")
    out(loop.health("starting", "", _source_stats(source)))
    if encoder is not None:
        encoder.start()
    capture.start()
    last_health, frames_then = clock(), 0
    try:
        while not stop.is_set():
            if commands is not None:
                _drain_commands(commands, clipper, out, config.name)
            frame = mailbox.get(timeout=0.5)
            if frame is not None:
                for item in loop.process(frame, mailbox.take_dropped()):
                    out(item)
            elif mailbox.closed:
                break
            now = clock()
            if now - last_health >= health_seconds:
                fresh = loop.frames > frames_then
                if fresh:
                    status, message = "ok", ""
                elif capture.error is not None:
                    status, message = "error", f"{type(capture.error).__name__}: {capture.error}"
                else:
                    status, message = "no_frames", "waiting for frames"
                if encoder is not None and encoder.error is not None:
                    message = f"{message}; clip encoder: {encoder.error}".lstrip("; ")
                out(loop.health(status, message, _source_stats(source)))
                last_health, frames_then = now, loop.frames
    finally:
        capture.stop()
        capture.join(timeout=5.0)
        if encoder is not None:
            encoder.stop()
        if commands is not None:  # a record_stop sent just before `off` must still cut its clip
            _drain_commands(commands, clipper, out, config.name, wait=0.2)
        if clipper is not None:
            clipper.close()
        if recorder is not None:
            recorder.close()
        message = f"{type(capture.error).__name__}: {capture.error}" if capture.error else ""
        out(loop.health("stopped", message, _source_stats(source)))


def camera_process_main(config: CameraConfig, pose: PoseConfig, items, stop, commands=None) -> None:
    """multiprocessing target (spawn): one camera, items to the coordinator's queue, clip commands from `commands`."""

    def out(item) -> None:
        try:
            items.put(item, timeout=1.0)
        except queue.Full:  # the coordinator is stuck: drop rather than stall capture
            pass

    try:
        run_camera(config, pose, out, stop, commands=commands)
    except Exception as exc:
        out(CameraHealth(config.name, time.time(), "error", message=f"{type(exc).__name__}: {exc}"))
        raise
