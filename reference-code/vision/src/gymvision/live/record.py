"""Raw session recording with capture timestamps, and reading recordings back."""

from __future__ import annotations

import json
import os
import threading
from collections.abc import Iterator, Mapping
from datetime import UTC, datetime
from fractions import Fraction
from pathlib import Path

import cv2
import numpy as np

from gymvision.live.frames import Frame
from gymvision.live.sources import decode_file
from gymvision.live.wire import Packet

KINDS = ("frames", "packets")
DEFAULT_RECORDINGS = Path("/data/gym-app/recordings")  # the box's HDD: recordings are big, the NVMe is shared
RECORDINGS_ENV = "GYM_RECORDINGS"


def recording_dir(
    output: Path | None, force: bool = False, env: Mapping[str, str] = os.environ, now: datetime | None = None
) -> Path:
    """Where a recording goes: `output`, or a new <UTC timestamp> directory under $GYM_RECORDINGS (default
    /data/gym-app/recordings). Raises ValueError for a relative path, or (unless force) one inside a git work tree:
    recordings are video of people and must never be committed."""
    if output is None:
        root = Path(env.get(RECORDINGS_ENV) or DEFAULT_RECORDINGS)
        if not root.is_absolute():
            raise ValueError(f"${RECORDINGS_ENV} must be an absolute path, got {str(root)!r}")
        output = root / (now or datetime.now(UTC)).strftime("%Y%m%dT%H%M%SZ")
    return _outside_repos(output, "the recording directory", force)


def clips_root(root: Path | None, force: bool = False, env: Mapping[str, str] = os.environ) -> Path:
    """Where per-set clips go (`gymvision live --clips`): `root`, or $GYM_RECORDINGS (default
    /data/gym-app/recordings) itself. The same rules as recording_dir: absolute, and (unless force) not inside a git
    work tree."""
    if root is None:
        root = Path(env.get(RECORDINGS_ENV) or DEFAULT_RECORDINGS)
        if not root.is_absolute():
            raise ValueError(f"${RECORDINGS_ENV} must be an absolute path, got {str(root)!r}")
    return _outside_repos(root, "the clips directory", force)


def _outside_repos(output: Path, what: str, force: bool) -> Path:
    if not output.is_absolute():
        raise ValueError(f"{what} must be an absolute path, got {str(output)!r}")
    if not force:
        repo = _git_work_tree(output)
        if repo is not None:
            raise ValueError(
                f"{output} is inside the git work tree {repo}; recordings must not land in a repo "
                "(give a path outside it, e.g. under /data/gym-app/recordings, or --force)"
            )
    return output


def _git_work_tree(path: Path) -> Path | None:
    """The work tree containing `path` (which need not exist yet), or None."""
    for parent in [path, *path.parents]:
        if (parent / ".git").exists():
            return parent
    return None


class MjpegWriter:
    """Writes BGR frames as an MJPEG AVI: OpenCV's JPEG encoder and FFmpeg's AVI muxer (PyAV). OpenCV's own MJPEG
    VideoWriter takes about 30 ms for a 1920x1200 frame, a whole frame's time at 30 fps; this takes about 10 ms."""

    def __init__(self, path: Path, size: tuple[int, int], fps: float, quality: int) -> None:
        import av

        self._av, self.size, self.quality = av, size, quality
        self._container = av.open(str(path), "w", format="avi")
        self._stream = self._container.add_stream("mjpeg", rate=Fraction(fps).limit_denominator(1000))
        self._stream.width, self._stream.height = size
        self._stream.pix_fmt = "yuvj420p"
        self._n = 0

    def write(self, image: np.ndarray) -> None:
        if (image.shape[1], image.shape[0]) != self.size:
            raise ValueError(f"a {image.shape[1]}x{image.shape[0]} frame in a {self.size[0]}x{self.size[1]} recording")
        ok, jpeg = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, self.quality])
        if not ok:
            raise OSError("JPEG encoding failed")
        packet = self._av.Packet(jpeg.tobytes())
        packet.stream, packet.time_base = self._stream, 1 / self._stream.codec_context.rate
        packet.pts = packet.dts = self._n
        packet.is_keyframe = True
        self._container.mux(packet)
        self._n += 1

    def release(self) -> None:
        self._container.close()


class Recorder:
    """Records one camera into `directory`: kind "frames" writes upright frames as MJPEG (<camera>.avi), kind
    "packets" writes the Pi's H.264 packets as they came (<camera>.h264, from the first keyframe; still in the
    sensor's orientation, `rotate` is applied when reading). `stem` names the files instead of the camera (a clip's
    later parts: side-p2.h264; read them with iter_recording(directory, stem)). Thread-safe; use as a context
    manager."""

    def __init__(
        self,
        directory: str | Path,
        camera: str,
        source: str = "",
        rotate: int = 0,
        fps: float = 30.0,
        quality: int = 85,
        kind: str = "frames",
        stem: str | None = None,
    ) -> None:
        if kind not in KINDS:
            raise ValueError(f"kind must be one of {KINDS}, got {kind!r}")
        self.dir = Path(directory)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.camera, self.source, self.rotate, self.fps, self.quality, self.kind = (
            camera, source, rotate, fps, quality, kind,
        )  # fmt: skip
        stem = stem or camera
        self.video_path = self.dir / f"{stem}.{'avi' if kind == 'frames' else 'h264'}"
        self.meta_path = self.dir / f"{stem}.meta.json"
        ts_path = self.dir / f"{stem}.ts.jsonl"
        if self.video_path.exists() or self.meta_path.exists() or ts_path.exists():
            raise FileExistsError(f"{self.video_path} exists; recordings are never overwritten")
        self._ts = open(ts_path, "w", buffering=1)  # line-buffered: on disk per frame
        self._writer: MjpegWriter | None = None
        self._h264 = None
        self._lock = threading.Lock()
        self.frames = 0
        self.skipped = 0
        self.t_first: float | None = None
        self.t_last: float | None = None
        self.started_at = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")

    def __enter__(self) -> Recorder:
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def write_frame(self, frame: Frame) -> None:
        with self._lock:
            if self._writer is None:
                h, w = frame.image.shape[:2]
                self._writer = MjpegWriter(self.video_path, (w, h), self.fps, self.quality)
            self._writer.write(frame.image)
            self._stamp(frame.seq, frame.t)

    def write_packet(self, packet: Packet) -> None:
        with self._lock:
            if self._h264 is None:
                if not packet.keyframe:
                    self.skipped += 1
                    return
                self._h264 = open(self.video_path, "wb")
            self._h264.write(packet.payload)
            self._stamp(packet.seq, packet.timestamp_ns / 1e9)

    def _stamp(self, seq: int, t: float) -> None:
        self._ts.write(json.dumps({"seq": int(seq), "t": round(float(t), 6)}) + "\n")
        self.frames += 1
        self.t_first = t if self.t_first is None else self.t_first
        self.t_last = t

    def close(self) -> None:
        """Close the files and write meta.json. Every step is tried even if one fails (a full disk fails the flush
        of the video, the timestamps and meta.json); the first error is raised at the end. Closing again does
        nothing."""
        with self._lock:
            if self._ts.closed:
                return
            error: BaseException | None = None
            video = [f for f in (self._writer and self._writer.release, self._h264 and self._h264.close) if f]
            for step in [*video, self._ts.close, self._write_meta]:
                try:
                    step()
                except Exception as exc:
                    error = error or exc
            if error is not None:
                raise error

    def _write_meta(self) -> None:
        meta = {
            "camera": self.camera,
            "kind": self.kind,
            "file": self.video_path.name,
            "source": self.source,
            "rotate": self.rotate,
            "fps": self.fps,
            "frames": self.frames,
            "skipped_before_keyframe": self.skipped,
            "started_at": self.started_at,
            "t_first": self.t_first,
            "t_last": self.t_last,
        }
        self.meta_path.write_text(json.dumps(meta, indent=2))


def load_timestamps(path: str | Path) -> list[dict]:
    return [json.loads(line) for line in Path(path).read_text().splitlines() if line.strip()]


def recording_meta(directory: str | Path, camera: str) -> dict:
    return json.loads((Path(directory) / f"{camera}.meta.json").read_text())


def iter_recording(directory: str | Path, camera: str) -> Iterator[Frame]:
    """A recording's frames as fast as they decode (no pacing), upright, with their capture times."""
    directory = Path(directory)
    meta = recording_meta(directory, camera)
    stamps = load_timestamps(directory / f"{camera}.ts.jsonl")
    rotate = meta["rotate"] if meta["kind"] == "packets" else 0
    for (_, image), stamp in zip(decode_file(directory / meta["file"], rotate, None), stamps):
        yield Frame(stamp["t"], image, stamp["seq"])
