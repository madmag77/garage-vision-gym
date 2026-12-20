"""Frame sources: replayed files, V4L2 webcams (side or front) and the Pi front camera."""

from __future__ import annotations

import argparse
import math
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from gymvision.live.frames import Frame
from gymvision.video import iter_frames, prepare_frame

H264_FPS = 30.0  # raw .h264 recordings carry no frame rate; their .ts.jsonl has the real times
DEFAULT_SIZE = (1920, 1080)  # a webcam's capture size (--side-size, --front-size), before rotation


def decode_file(path: str | Path, rotate: int = 0, max_side: int | None = None) -> Iterator[tuple[float, np.ndarray]]:
    """(seconds from the start, upright BGR image) for each frame of a video file or a raw .h264 recording."""
    path = Path(path)
    if path.suffix == ".h264":
        import av

        with av.open(str(path), format="h264") as container:
            for i, frame in enumerate(container.decode(video=0)):
                yield i / H264_FPS, prepare_frame(frame.to_ndarray(format="bgr24"), rotate, max_side)
        return
    for t, image in iter_frames(path, rotate):
        yield t, prepare_frame(image, 0, max_side) if max_side else image


@dataclass(frozen=True)
class ReplayAnchor:
    """A replay epoch shared by several ReplaySources: the recorded capture time `recorded` plays at wall-clock time
    `wall`. Two cameras of a session replayed with the same anchor keep their recorded relative timing, however far
    apart their sources start iterating (e.g. in separate camera processes)."""

    wall: float
    recorded: float


def replay_anchor(specs: Sequence[str | None], wall: float | None = None) -> ReplayAnchor:
    """The anchor for replaying several source specs together: the earliest first capture time of their rec:
    recordings plays at `wall` (default now). Give it to every source with open_source(..., anchor=...). Specs that
    are not rec: (or None) are skipped; file: replays start at `wall`."""
    from gymvision.live.record import recording_meta

    firsts = []
    for spec in specs:
        if spec and spec.startswith("rec:"):
            directory, _, camera = spec[len("rec:") :].rpartition(":")
            t_first = recording_meta(directory, camera).get("t_first")
            if t_first is not None:
                firsts.append(float(t_first))
    return ReplayAnchor(time.time() if wall is None else wall, min(firsts) if firsts else 0.0)


class ReplaySource:
    """Plays a file at real-time pace, like a camera: each frame is delivered when it is due and stamped with that
    time, so latency and drops behave as live. `timestamps` (recorded capture times, one per frame) replace the
    file's frame rate. max_side 1920 brings phone 4K down to the cameras' 1080p.

    Without an anchor the first frame is due when iteration starts. With one, a frame with recorded time r is due at
    anchor.wall + (r - anchor.recorded) (a file without timestamps starts at anchor.wall), so two sources sharing an
    anchor keep their recorded offset. Frames already past due when the source starts are delivered at once, stamped
    with their due time."""

    def __init__(
        self,
        path: str | Path,
        rotate: int = 0,
        max_side: int | None = 1920,
        loop: bool = False,
        timestamps: Sequence[float] | None = None,
        clock: Callable[[], float] = time.time,
        sleep: Callable[[float], None] | None = None,
        anchor: ReplayAnchor | None = None,
    ) -> None:
        self.path, self.rotate, self.max_side, self.loop = Path(path), rotate, max_side, loop
        self.timestamps = list(timestamps) if timestamps is not None else None
        self.anchor = anchor
        self._clock = clock
        self._stop = threading.Event()
        self._sleep = sleep if sleep is not None else self._stop.wait

    def close(self) -> None:
        self._stop.set()

    def first_image(self) -> np.ndarray | None:
        """The first frame's image, as iteration would give it (for warming up a pose model before the replay)."""
        frames = decode_file(self.path, self.rotate, self.max_side)
        try:
            return next((image for _, image in frames), None)
        finally:
            frames.close()  # releases the decoder (the capture, the av container) now, not at garbage collection

    def __iter__(self) -> Iterator[Frame]:
        if self.anchor is None:
            t0 = self._clock()
        elif self.timestamps:
            t0 = self.anchor.wall + (self.timestamps[0] - self.anchor.recorded)
        else:
            t0 = self.anchor.wall
        offset, seq = 0.0, 0
        while not self._stop.is_set():
            last = None
            for i, (rel, image) in enumerate(decode_file(self.path, self.rotate, self.max_side)):
                if self._stop.is_set():
                    return
                if self.timestamps is not None:
                    if i >= len(self.timestamps):
                        break
                    rel = self.timestamps[i] - self.timestamps[0]
                due = t0 + offset + rel
                wait = due - self._clock()
                if wait > 0:
                    self._sleep(wait)
                yield Frame(due, image, seq)
                seq += 1
                last = rel
            if not self.loop or last is None:
                return
            offset += last + 1.0 / H264_FPS


def capture_time(buffer_ms: float | None, now_real: float, now_mono: float, max_age_s: float = 0.5) -> float:
    """Capture time on the realtime clock from a V4L2 buffer timestamp (ms, CLOCK_MONOTONIC for UVC cameras, as
    OpenCV's CAP_PROP_POS_MSEC reports it). Falls back to now_real when the timestamp is missing or implausible."""
    if buffer_ms is None or not math.isfinite(buffer_ms) or buffer_ms <= 0:
        return now_real
    age = now_mono - buffer_ms / 1000.0
    if not 0.0 <= age <= max_age_s:
        return now_real
    return now_real - age


def parse_controls(text: str) -> dict[str, str]:
    """Parse "name=value,name=value" into {name: value}."""
    out = {}
    for item in filter(None, (s.strip() for s in text.split(","))):
        name, sep, value = item.partition("=")
        if not sep or not name.strip():
            raise ValueError(f"bad control {item!r}; expected name=value")
        out[name.strip()] = value.strip()
    return out


def parse_size(text: str) -> tuple[int, int]:
    """Parse "WxH" (e.g. 1280x720) into (width, height); an argparse type."""
    width, sep, height = text.lower().partition("x")
    try:
        size = (int(width), int(height)) if sep else None
    except ValueError:
        size = None
    if size is None or min(size) <= 0:
        raise argparse.ArgumentTypeError(f"bad size {text!r}; expected WxH, e.g. 1280x720")
    return size


def v4l2_ctl_command(device: str, controls: dict[str, str]) -> list[str]:
    return ["v4l2-ctl", "-d", device, "--set-ctrl", ",".join(f"{k}={v}" for k, v in controls.items())]


def is_mode_control(name: str) -> bool:
    """A control that switches an automatic mode (auto_exposure, white_balance_automatic, focus_automatic_continuous,
    ..._auto), which makes other controls active or inactive."""
    return name.startswith("auto_") or name.endswith(("_auto", "_automatic")) or "_automatic_" in name


def _fourcc(value: float) -> str:
    chars = (chr((int(value) >> 8 * i) & 0xFF) for i in range(4))
    return "".join(c if c.isprintable() else "?" for c in chars)  # a driver that reports none gives 0


class MjpegDecoder:
    """MJPEG buffer -> BGR image with FFmpeg's decoder (PyAV). libjpeg, which OpenCV decodes with, prints "Corrupt
    JPEG data: N extraneous bytes before marker" to stderr for every frame of some webcams (the C310), which would
    flood the container's logs in hours; FFmpeg decodes the same frames silently (PyAV leaves its logging off) and
    faster. ValueError for a buffer that gives no picture."""

    def __init__(self) -> None:
        import av

        self._av = av
        self._codec = av.CodecContext.create("mjpeg", "r")

    def __call__(self, data: bytes) -> np.ndarray:
        if not data:  # an empty packet is FFmpeg's end of stream: every later frame would fail to decode
            raise ValueError("empty buffer")
        try:
            frames = self._codec.decode(self._av.Packet(data))
        except self._av.error.FFmpegError as exc:
            raise ValueError(f"not a JPEG: {exc}") from exc
        if not frames:
            raise ValueError("no picture in the buffer")
        return frames[-1].to_ndarray(format="bgr24")


class V4L2Source:
    """A webcam (side or front): MJPEG width x height (default 1920x1080) at 30 fps through OpenCV's V4L2 backend, two
    driver buffers, rotated upright. A camera that negotiates another size or format (V4L2 silently picks the nearest it
    has) is an error, not a different picture. OpenCV hands over the raw MJPEG buffer, decoded by `decoder_factory`
    (MjpegDecoder): a frame that fails to decode is skipped and counted (decode_errors), a second's worth in a row
    reopens the camera. Frames are stamped with the driver's buffer time (capture_time). Controls (fixed exposure,
    focus) are applied with v4l2-ctl after opening. A failing camera is reopened every `retry_seconds` until closed."""

    def __init__(
        self,
        device: str,
        width: int = DEFAULT_SIZE[0],
        height: int = DEFAULT_SIZE[1],
        fps: int = 30,
        rotate: int = 90,
        controls: dict[str, str] | None = None,
        run: Callable = subprocess.run,
        capture_factory: Callable | None = None,
        decoder_factory: Callable[[], Callable[[bytes], np.ndarray]] = MjpegDecoder,
        clock: Callable[[], float] = time.time,
        monotonic: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] | None = None,
        retry_seconds: float = 1.0,
    ) -> None:
        self.device, self.width, self.height, self.fps, self.rotate = device, width, height, fps, rotate
        self.controls = dict(controls or {})
        self._run = run
        self._factory = capture_factory or (lambda dev: cv2.VideoCapture(dev, cv2.CAP_V4L2))
        self._decoder_factory = decoder_factory
        self._clock, self._monotonic = clock, monotonic
        self._stop = threading.Event()
        self._sleep = sleep if sleep is not None else self._stop.wait
        self.retry_seconds = retry_seconds
        self.reopens = 0
        self.decode_errors = 0
        self.last_error: str | None = None

    def close(self) -> None:
        self._stop.set()

    def stats(self) -> dict:
        return {"size": f"{self.width}x{self.height}", "decode_errors": self.decode_errors, "reopens": self.reopens}

    def _apply_controls(self) -> None:
        # mode switches first, alone: the C310 drops a write to a control still inactive under its auto mode
        if not self.controls:
            return
        modes = {k: v for k, v in self.controls.items() if is_mode_control(k)}
        calls = [modes, self.controls] if modes and modes != self.controls else [self.controls]
        for controls in calls:
            result = self._run(v4l2_ctl_command(self.device, controls), capture_output=True, text=True)
            if result.returncode != 0:
                print(f"warning: v4l2-ctl on {self.device} failed: {result.stderr.strip()}", file=sys.stderr)

    def _open(self):
        cap = self._factory(self.device)
        try:
            if not cap.isOpened():
                raise OSError(f"cannot open {self.device}")
            cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
            cap.set(cv2.CAP_PROP_FRAME_WIDTH, self.width)
            cap.set(cv2.CAP_PROP_FRAME_HEIGHT, self.height)
            cap.set(cv2.CAP_PROP_FPS, self.fps)
            # One buffer halves the frame rate: while we hold it the camera has nowhere to put the next frame and
            # skips it. With two it delivers every frame, and no older one waits while the reader keeps up.
            cap.set(cv2.CAP_PROP_BUFFERSIZE, 2)
            cap.set(cv2.CAP_PROP_CONVERT_RGB, 0)  # the MJPEG buffer as it came: decoded by MjpegDecoder, not libjpeg
            got = (_fourcc(cap.get(cv2.CAP_PROP_FOURCC)), int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)),
                   int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT)))  # fmt: skip
            if got != ("MJPG", self.width, self.height):
                raise OSError(
                    f"{self.device}: asked for MJPG {self.width}x{self.height}, the camera gives "
                    f"{got[0]} {got[1]}x{got[2]}; list its sizes with `v4l2-ctl -d {self.device} --list-formats-ext` "
                    "and pick an MJPG one (--side-size / --front-size)"
                )
            self._apply_controls()  # a missing v4l2-ctl raises (FileNotFoundError): the capture is released below
        except BaseException:
            cap.release()
            raise
        return cap

    def __iter__(self) -> Iterator[Frame]:
        seq, opened_before = 0, False
        while not self._stop.is_set():
            try:
                cap = self._open()
            except OSError as exc:
                self.last_error = str(exc)
                self._sleep(self.retry_seconds)
                continue
            if opened_before:
                self.reopens += 1
            opened_before = True
            try:
                decode, failed, good = self._decoder_factory(), 0, False
                while not self._stop.is_set():
                    if not cap.grab():
                        self.last_error = f"{self.device}: grab failed"
                        break
                    now_real, now_mono = self._clock(), self._monotonic()
                    t = capture_time(cap.get(cv2.CAP_PROP_POS_MSEC), now_real, now_mono)
                    ok, buffer = cap.retrieve()
                    if not ok or buffer is None:
                        self.last_error = f"{self.device}: retrieve failed"
                        break
                    try:
                        image = decode(buffer.tobytes())
                    except ValueError as exc:
                        self.decode_errors += 1
                        failed += 1
                        if failed >= self.fps:  # a second of broken frames: start the camera again
                            self.last_error = f"{self.device}: {failed} frames in a row failed to decode ({exc})"
                            break
                        continue
                    failed = 0
                    if not good:  # frames again: the error that made us (re)open is over
                        good, self.last_error = True, None
                    yield Frame(t, prepare_frame(image, self.rotate), seq)
                    seq += 1
            finally:
                cap.release()
            if not self._stop.is_set():
                self._sleep(self.retry_seconds)


def open_source(
    spec: str,
    rotate: int = 0,
    controls: dict[str, str] | None = None,
    loop: bool = False,
    on_packet=None,
    decode: bool = True,
    anchor: ReplayAnchor | None = None,
    size: tuple[int, int] | None = None,
):
    """A frame source from a spec:
    v4l2:/dev/video0         a webcam, side or front (MJPEG at `size`, default 1920x1080, 30 fps)
    listen:[HOST:]PORT       the Pi front camera: listen for its capture service (default host 0.0.0.0)
    file:PATH                a video file replayed at real-time pace
    rec:DIR:CAMERA           a camera of a gymvision recording, at real-time pace with its recorded times

    anchor (replays only): a shared replay epoch from replay_anchor(), so that the cameras' replays keep their
    recorded relative timing. Without it each replay starts when it is first iterated.
    size (v4l2: only): (width, height) to capture, before rotation; one of the camera's MJPEG sizes (`v4l2-ctl -d
    DEV --list-formats-ext`). A camera that cannot give it is an error (V4L2Source), not a different picture.
    """
    kind, _, rest = spec.partition(":")
    if kind == "v4l2" and rest:
        width, height = size or DEFAULT_SIZE
        return V4L2Source(rest, width, height, rotate=rotate, controls=controls)
    if kind == "listen" and rest:
        host, _, port = rest.rpartition(":")
        from gymvision.live.front import FrontReceiver

        return FrontReceiver(host or "0.0.0.0", int(port), rotate=rotate, on_packet=on_packet, decode=decode)
    if kind == "file" and rest:
        return ReplaySource(rest, rotate=rotate, loop=loop, anchor=anchor)
    if kind == "rec" and rest:
        from gymvision.live.record import load_timestamps, recording_meta

        directory, _, camera = rest.rpartition(":")
        meta = recording_meta(directory, camera)
        stamps = [s["t"] for s in load_timestamps(Path(directory) / f"{camera}.ts.jsonl")]
        packets_rotate = meta["rotate"] if meta["kind"] == "packets" else 0
        return ReplaySource(
            Path(directory) / meta["file"], rotate=packets_rotate, loop=loop, timestamps=stamps, anchor=anchor
        )
    raise ValueError(f"unknown source {spec!r}; expected v4l2:DEVICE, listen:[HOST:]PORT, file:PATH or rec:DIR:CAMERA")
