"""Per-set recording (M3 plan Decision 7, spec §7).

H264Encoder: BGR frames -> H.264 access units (NVENC when PyAV's FFmpeg can open it on this machine, else libx264),
one keyframe per GOP, no B-frames, in-band SPS/PPS so a clip can start at any keyframe.
ClipEncoderThread: encodes the side webcam's frames off the capture thread (bounded queue; drops are counted).
Clipper: a ring of one camera's packets and a hold-back writer for one clip at a time (see the M3 plan, Task 22)."""

from __future__ import annotations

import functools
import logging
import math
import queue
import re
import shutil
import threading
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

import av
import numpy as np

from gymvision.live.frames import Frame
from gymvision.live.record import Recorder
from gymvision.live.wire import FLAG_KEYFRAME, FRAME, Packet

log = logging.getLogger(__name__)

EPS = 1e-6  # 1 µs: packet times go through integer nanoseconds and back
MIN_FREE_BYTES = 2 * 10**9  # a record_start is refused with less free space than this on the clips disk
CLIP_NAME = re.compile(r"^[A-Za-z0-9_-]{1,64}/[A-Za-z0-9_-]{1,64}$")  # "<session_id>/<set_id>": no path tricks
ENCODER_OPTIONS = {
    "h264_nvenc": lambda gop: {"preset": "p4", "tune": "ll", "rc": "cbr"},
    "libx264": lambda gop: {
        "preset": "veryfast",
        "tune": "zerolatency",
        "x264-params": f"keyint={gop}:min-keyint={gop}:scenecut=0:bframes=0",
    },
}


# commands and results ----------------------------------------------------------------------------------------------


def validate_clip_command(command: dict) -> None:
    name = command.get("command")
    if name not in ("record_start", "record_stop"):
        raise ValueError(f"not a clip command: {name!r}")
    if not isinstance(command.get("clip"), str) or not CLIP_NAME.match(command["clip"]):
        raise ValueError("clip must be '<session>/<set>' (letters, digits, - and _)")
    key = "t_from" if name == "record_start" else "t_to"
    value = command.get(key)
    if isinstance(value, bool) or not isinstance(value, int | float) or not math.isfinite(value):
        raise ValueError(f"{name} needs a numeric {key}")


@dataclass(frozen=True)
class ClipDone:
    camera: str
    clip: str
    status: str  # saved | discarded | empty | error
    file: str | None = None  # relative to the clips root
    t_start: float | None = None
    t_end: float | None = None
    frames: int = 0
    message: str = ""
    part: int = 1  # 2, 3, ...: the clip went on in a new vision process (the earlier part was saved on shutdown)


def clip_event(done: ClipDone, t: float) -> dict:
    return {
        "type": "recording", "t": t, "clip": done.clip, "camera": done.camera, "status": done.status,
        "file": done.file, "t_start": done.t_start, "t_end": done.t_end, "frames": done.frames,
        "message": done.message, "part": done.part,
    }  # fmt: skip


def part_stem(camera: str, part: int) -> str:
    """A clip part's file name stem: side, side-p2, side-p3, ..."""
    return camera if part == 1 else f"{camera}-p{part}"


PART_SUFFIXES = (".h264", ".ts.jsonl", ".meta.json")


# encoding ----------------------------------------------------------------------------------------------------------


class H264Encoder:
    def __init__(self, codec: str = "auto", bitrate: int = 8_000_000, fps: int = 30, gop: int = 30) -> None:
        self.codec = pick_encoder(codec) if codec == "auto" else codec
        self.bitrate, self.fps, self.gop = bitrate, fps, gop
        self._ctx = None
        self._pts = 0
        self._times: dict[int, float] = {}

    def _open(self, width: int, height: int) -> None:
        ctx = av.CodecContext.create(self.codec, "w")
        ctx.width, ctx.height, ctx.pix_fmt = width, height, "yuv420p"
        ctx.time_base = Fraction(1, self.fps)
        ctx.framerate = Fraction(self.fps, 1)
        ctx.bit_rate = self.bitrate
        ctx.gop_size = self.gop
        ctx.max_b_frames = 0
        ctx.options = ENCODER_OPTIONS.get(self.codec, lambda gop: {})(self.gop)
        ctx.open()
        self._ctx = ctx

    def encode(self, image: np.ndarray, t: float) -> list[tuple[bytes, bool, float]]:
        """(access unit, keyframe, capture time) for each packet the encoder has ready."""
        h, w = image.shape[:2]
        image = image[: h - h % 2, : w - w % 2]  # yuv420p needs even sizes
        if self._ctx is None:
            self._open(image.shape[1], image.shape[0])
        frame = av.VideoFrame.from_ndarray(np.ascontiguousarray(image), format="bgr24").reformat(format="yuv420p")
        frame.pts = self._pts
        self._times[self._pts] = t
        self._pts += 1
        return self._collect(self._ctx.encode(frame))

    def flush(self) -> list[tuple[bytes, bool, float]]:
        return [] if self._ctx is None else self._collect(self._ctx.encode(None))

    def _collect(self, packets) -> list[tuple[bytes, bool, float]]:
        out = []
        for p in packets:
            t = self._times.pop(p.pts, None)
            if t is not None:
                out.append((bytes(p), bool(p.is_keyframe), t))
        return out


@functools.cache
def pick_encoder(preferred: str = "auto") -> str:
    """The first H.264 encoder that opens and encodes a frame here: NVENC on the box (if this PyAV build has it and
    the container sees the GPU's video engine), else libx264."""
    names = ["h264_nvenc", "libx264"] if preferred == "auto" else [preferred]
    for name in names:
        if name not in av.codecs_available:
            continue
        try:
            encoder = H264Encoder(name, bitrate=1_000_000, fps=30, gop=30)
            encoder.encode(np.zeros((256, 256, 3), np.uint8), 0.0)
            encoder.flush()
            return name
        except Exception as exc:  # e.g. NVENC listed but no GPU or driver support
            log.info("H.264 encoder %s is not usable here: %s", name, exc)
    raise RuntimeError(f"no usable H.264 encoder among {', '.join(names)}")


class ClipEncoderThread(threading.Thread):
    """Encodes frames into a Clipper on its own thread, so the capture thread never waits for the encoder."""

    def __init__(self, encoder: H264Encoder, clipper: Clipper, max_queue: int = 30) -> None:
        super().__init__(name=f"clip-encoder-{clipper.camera}", daemon=True)
        self.encoder, self.clipper = encoder, clipper
        self._q: queue.Queue[Frame | None] = queue.Queue(maxsize=max_queue)
        self.dropped = 0
        self.error: BaseException | None = None
        self._seq = 0

    def submit(self, frame: Frame) -> None:
        try:
            self._q.put_nowait(frame)
        except queue.Full:
            self.dropped += 1

    def _feed(self, encoded) -> None:
        for data, key, t in encoded:
            self.clipper.feed(Packet(FRAME, data, self._seq, round(t * 1e9), FLAG_KEYFRAME if key else 0))
            self._seq += 1

    def run(self) -> None:
        try:
            while (frame := self._q.get()) is not None:
                self._feed(self.encoder.encode(frame.image, frame.t))
            self._feed(self.encoder.flush())
        except Exception as exc:  # reported in the camera's health; clips from here on are empty
            self.error = exc
            log.exception("clip encoder failed")

    def stop(self, timeout: float = 10.0) -> None:
        """Encode what is queued, flush the encoder, end the thread."""
        if not self.is_alive():  # never started, or it failed: nobody takes from the (maybe full) queue
            return
        try:
            self._q.put(None, timeout=timeout)
        except queue.Full:
            pass
        self.join(timeout)


# clips -------------------------------------------------------------------------------------------------------------


def _t(packet: Packet) -> float:
    return packet.timestamp_ns / 1e9


@dataclass
class _Clip:
    name: str
    t_from: float
    t_to: float | None = None
    begin_t: float | None = None  # the keyframe the clip starts at
    written_t: float = -math.inf
    recorder: Recorder | None = None
    part: int = 1  # the first part with no files when the clip started (Clipper._next_part)


class Clipper:
    def __init__(
        self,
        root: str | Path,
        camera: str,
        on_done: Callable[[ClipDone], None],
        rotate: int = 0,
        source: str = "",
        keep_s: float = 20.0,
        hold_s: float = 45.0,
        max_clip_s: float = 600.0,
        fps: float = 30.0,
        min_free_bytes: int = MIN_FREE_BYTES,
    ) -> None:
        self.root, self.camera, self.on_done = Path(root), camera, on_done
        self.min_free_bytes = min_free_bytes
        self.rotate, self.source, self.fps = rotate, source, fps
        self.keep_s, self.hold_s, self.max_clip_s = keep_s, hold_s, max_clip_s
        self._buf: deque[Packet] = deque()
        self._clip: _Clip | None = None
        self._lock = threading.Lock()
        self.newest_t: float | None = None

    # called from the packet thread, and from the camera loop for commands -------------------------------------------

    def feed(self, packet: Packet) -> None:
        with self._lock:
            self._buf.append(packet)
            self.newest_t = _t(packet)
            self._pump()
            self._trim()

    def start(self, clip: str, t_from: float) -> None:
        with self._lock:
            if self._clip is not None and self._clip.name == clip:  # core re-sent it (it restored the set)
                log.debug("record_start for %s, which is already recording: kept as it is", clip)
                return
            if self._clip is not None:  # no stop came for the previous one: end it where this one starts
                previous = self._clip
                previous.t_to = previous.t_to if previous.t_to is not None else t_from
                self._pump(final=True)
            part = self._next_part(clip)  # fixed now: an empty clip's event names the part it would have been
            refused = self._no_room()
            if refused:
                log.error("%s: not recording %s: %s", self.camera, clip, refused)
                self.on_done(ClipDone(self.camera, clip, "error", message=refused, part=part))
                return
            self._clip = _Clip(clip, t_from, part=part)
            self._pump()

    def stop(self, clip: str, t_to: float, discard: bool = False) -> None:
        with self._lock:
            c = self._clip
            if c is None or c.name != clip:
                return  # already finished (capped) or never started here
            if discard:
                self._clip = None
                self._remove(c, every_part=True)
                self.on_done(ClipDone(self.camera, c.name, "discarded", part=c.part))
                return
            c.t_to = t_to
            self._pump()

    def close(self) -> None:
        """The camera is stopping: finish the open clip with what has arrived."""
        with self._lock:
            if self._clip is not None:
                self._pump(final=True)

    # internals (lock held) ----------------------------------------------------------------------------------------

    def _no_room(self) -> str:
        """Why a new clip can't be recorded for lack of disk space ("" if it can)."""
        if self.min_free_bytes <= 0:
            return ""
        where = self.root
        while not where.exists() and where != where.parent:
            where = where.parent
        try:
            free = shutil.disk_usage(where).free
        except OSError as exc:
            return f"cannot read the free space on {self.root}: {exc}"
        if free >= self.min_free_bytes:
            return ""
        return (f"only {free / 1e9:.1f} GB free on {self.root} (a clip needs {self.min_free_bytes / 1e9:.1f} GB "
                "free): make room on the disk")  # fmt: skip

    def _close(self, rec: Recorder) -> str:
        """Close a clip's recorder; the error ("" if none). A full disk fails here (the flush, meta.json): that must
        not escape into the camera loop or the encoder thread."""
        try:
            rec.close()
        except OSError as exc:
            return f"{type(exc).__name__}: {exc}"
        return ""

    def _begin(self, t_from: float) -> float | None:
        keys = [_t(p) for p in self._buf if p.keyframe]
        before = [t for t in keys if t <= t_from + EPS]
        if before:
            return before[-1]
        after = [t for t in keys if t > t_from]
        return after[0] if after else None

    def _pump(self, final: bool = False) -> None:
        c = self._clip
        if c is None:
            return
        if c.begin_t is None and self._buf:
            c.begin_t = self._begin(c.t_from)
        if c.begin_t is None:  # no keyframe yet
            if final or (c.t_to is not None and self.newest_t is not None and self.newest_t >= c.t_to - EPS):
                self._finish(c, "camera stopped" if final else "")
            return
        cap = c.begin_t + self.max_clip_s
        if c.t_to is not None:
            limit = c.t_to
        elif final:
            limit = self.newest_t
        else:
            limit = self.newest_t - self.hold_s
        limit = min(limit, cap)
        for p in self._buf:
            t = _t(p)
            if t < c.begin_t or t <= c.written_t:
                continue
            if t > limit + EPS:
                break
            self._write(c, p)
            if self._clip is not c:
                return  # _write failed and finished it (reported once)
        if c.t_to is not None and (final or self.newest_t >= c.t_to - EPS):
            self._finish(c, "camera stopped" if final and self.newest_t < c.t_to - EPS else "")
        elif final:
            self._finish(c, "camera stopped")
        elif self.newest_t - self.hold_s >= cap:
            self._finish(c, f"capped at {self.max_clip_s:.0f} s")

    def _write(self, c: _Clip, packet: Packet) -> None:
        try:
            if c.recorder is None:
                c.recorder = Recorder(self.root / c.name, self.camera, self.source, rotate=self.rotate, fps=self.fps,
                                      kind="packets", stem=part_stem(self.camera, c.part))  # fmt: skip
            c.recorder.write_packet(packet)
            c.written_t = _t(packet)
        except OSError as exc:  # disk full, permissions, ...
            self._clip = None
            if c.recorder is not None:
                self._close(c.recorder)  # it fails the same way, most likely: the write's error is the one reported
            log.error("%s: writing clip %s failed: %s", self.camera, c.name, exc)
            self.on_done(ClipDone(self.camera, c.name, "error", message=f"{type(exc).__name__}: {exc}", part=c.part))

    def _finish(self, c: _Clip, message: str = "") -> None:
        self._clip = None
        rec = c.recorder
        if rec is None or rec.frames == 0:
            if rec is not None:  # no recorder: this process wrote no files, and the clip's are earlier processes'
                self._remove(c)
            self.on_done(ClipDone(self.camera, c.name, "empty", message=message or "no video in the clip's time range",
                                  part=c.part))  # fmt: skip
            return
        error = self._close(rec)
        if error:
            log.error("%s: closing clip %s failed: %s", self.camera, c.name, error)
            self.on_done(ClipDone(self.camera, c.name, "error", message=error, part=c.part))
            return
        self.on_done(ClipDone(self.camera, c.name, "saved", f"{c.name}/{rec.video_path.name}", rec.t_first,
                              rec.t_last, rec.frames, message, c.part))  # fmt: skip

    def _next_part(self, clip: str) -> int:
        """The clip's first part number with no files yet: 1, or 2, 3, ... when vision restarted during the set (the
        earlier process saved what it had; a new name, since recordings are never overwritten)."""
        directory, part = self.root / clip, 1
        while any((directory / f"{part_stem(self.camera, part)}{suffix}").exists() for suffix in PART_SUFFIXES):
            part += 1
        return part

    def _remove(self, c: _Clip, every_part: bool = False) -> None:
        """Delete this camera's files of the clip's part (every_part: of all its parts, earlier processes' too),
        then the clip and session directories if they are empty."""
        if c.recorder is not None:
            self._close(c.recorder)  # its files go anyway
        directory = self.root / c.name
        parts = range(1, max(c.part, self._next_part(c.name)) + 1) if every_part else [c.part]
        names = [f"{part_stem(self.camera, n)}{suffix}" for n in parts for suffix in PART_SUFFIXES]
        for name in names:
            try:
                (directory / name).unlink(missing_ok=True)
            except OSError as exc:
                log.warning("%s: cannot delete %s: %s", self.camera, directory / name, exc)
        for d in (directory, directory.parent):
            try:
                d.rmdir()
            except OSError:
                break  # not empty (the other camera's files) or not there

    def _trim(self) -> None:
        c = self._clip
        horizon = self.newest_t - self.keep_s
        hard = self.newest_t - (self.keep_s + self.hold_s + 30.0)  # bound memory whatever happens
        while self._buf:
            t = _t(self._buf[0])
            needed = c is not None and (c.begin_t is None or t > c.written_t)
            if t < hard or (t < horizon and not needed):
                self._buf.popleft()
            else:
                break
