"""Halpe-26 keypoint sequences and their JSON fixture format."""

from __future__ import annotations

import gzip
import json
import warnings
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

HALPE26: tuple[str, ...] = (
    "nose", "left_eye", "right_eye", "left_ear", "right_ear",
    "left_shoulder", "right_shoulder", "left_elbow", "right_elbow",
    "left_wrist", "right_wrist", "left_hip", "right_hip",
    "left_knee", "right_knee", "left_ankle", "right_ankle",
    "head", "neck", "hip",
    "left_big_toe", "right_big_toe", "left_small_toe", "right_small_toe",
    "left_heel", "right_heel",
)  # fmt: skip
KP: dict[str, int] = {name: i for i, name in enumerate(HALPE26)}
N_KEYPOINTS = len(HALPE26)
FORMAT_VERSION = 1

SKELETON_EDGES: tuple[tuple[str, str], ...] = (
    ("left_ankle", "left_knee"), ("left_knee", "left_hip"),
    ("right_ankle", "right_knee"), ("right_knee", "right_hip"),
    ("left_hip", "right_hip"),
    ("left_shoulder", "left_hip"), ("right_shoulder", "right_hip"),
    ("left_shoulder", "right_shoulder"),
    ("left_shoulder", "left_elbow"), ("left_elbow", "left_wrist"),
    ("right_shoulder", "right_elbow"), ("right_elbow", "right_wrist"),
    ("neck", "head"),
    ("left_ankle", "left_heel"), ("left_ankle", "left_big_toe"),
    ("right_ankle", "right_heel"), ("right_ankle", "right_big_toe"),
)  # fmt: skip


@dataclass(eq=False)  # compared by identity: field-wise == on arrays is ambiguous
class KeypointSequence:
    """One person's keypoints over time.

    t: (T,) seconds from the start of the video; finite and non-decreasing.
    kps: (T, 26, 3) x and y in pixels plus confidence. A frame with no detected person is all-NaN;
        a single missing value is NaN too (null in JSON). An infinite value becomes NaN with a
        warning: it is a bad detection, and rejecting it here (or in save, as JSON cannot hold it)
        would throw away a whole extraction, which only builds the sequence after the last frame.
    meta: free-form JSON-able facts about how the keypoints were made (e.g. pose mode, det_every). Written as a
        top-level "meta" object only when non-empty, so fixtures without it keep their exact bytes; readers
        that don't know it ignore it.
    """

    t: np.ndarray
    kps: np.ndarray
    width: int
    height: int
    source: str = ""
    meta: dict = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.t = np.asarray(self.t, dtype=float)
        self.kps = np.asarray(self.kps, dtype=float)
        self.width = int(self.width)
        self.height = int(self.height)
        self.source = str(self.source)
        self.meta = dict(self.meta)
        if self.t.ndim != 1:
            raise ValueError("t must be one-dimensional")
        if not np.isfinite(self.t).all():
            raise ValueError("t must be finite")
        if np.any(np.diff(self.t) < 0):
            raise ValueError("t must be non-decreasing")
        expected = (len(self.t), N_KEYPOINTS, 3)
        if self.kps.shape != expected:
            raise ValueError(f"kps must have shape {expected}, got {self.kps.shape}")
        infinite = np.isinf(self.kps)
        if infinite.any():
            frames = np.unique(np.nonzero(infinite)[0])
            warnings.warn(
                f"{int(infinite.sum())} infinite keypoint value(s) in {len(frames)} frame(s) "
                f"(first: frame {frames[0]}) treated as missing",
                RuntimeWarning,
                stacklevel=3,
            )
            self.kps = np.where(infinite, np.nan, self.kps)

    def __len__(self) -> int:
        return len(self.t)

    def to_dict(self) -> dict:
        frames: list[list[float] | None] = []
        for row in self.kps:
            if np.isnan(row).all():
                frames.append(None)
                continue
            flat = np.column_stack([np.round(row[:, 0], 1), np.round(row[:, 1], 1), np.round(row[:, 2], 3)]).ravel()
            frames.append([None if np.isnan(v) else float(v) for v in flat])
        d = {
            "version": FORMAT_VERSION,
            "keypoint_format": "halpe26",
            "source": self.source,
            "width": self.width,
            "height": self.height,
        }
        if self.meta:
            d["meta"] = dict(self.meta)
        d["t"] = [round(float(x), 4) for x in self.t]
        d["frames"] = frames
        return d

    @classmethod
    def from_dict(cls, d: dict) -> KeypointSequence:
        if d.get("version") != FORMAT_VERSION:
            raise ValueError(f"unsupported fixture version {d.get('version')!r}")
        if d.get("keypoint_format") != "halpe26":
            raise ValueError(f"unsupported keypoint format {d.get('keypoint_format')!r}")
        t = np.asarray(d["t"], dtype=float)
        if len(d["frames"]) != len(t):
            raise ValueError("frames and t have different lengths")
        kps = np.full((len(t), N_KEYPOINTS, 3), np.nan)
        for i, frame in enumerate(d["frames"]):
            if frame is not None:  # null values become NaN; old files may hold a bare NaN instead
                values = [np.nan if v is None else v for v in frame]
                kps[i] = np.asarray(values, dtype=float).reshape(N_KEYPOINTS, 3)
        return cls(
            t=t,
            kps=kps,
            width=int(d["width"]),
            height=int(d["height"]),
            source=d.get("source", ""),
            meta=d.get("meta", {}),
        )

    def save(self, path: str | Path) -> None:
        """Write the fixture; a `.gz` suffix gzips it.

        Output is byte-for-byte deterministic (no gzip timestamp or file name), so rewriting an
        unchanged fixture leaves git with nothing to commit.
        """
        data = json.dumps(self.to_dict(), separators=(",", ":"), allow_nan=False).encode("utf-8")
        if str(path).endswith(".gz"):
            with open(path, "wb") as f, gzip.GzipFile(filename="", mode="wb", fileobj=f, mtime=0) as gz:
                gz.write(data)
        else:
            Path(path).write_bytes(data)

    @classmethod
    def load(cls, path: str | Path) -> KeypointSequence:
        if str(path).endswith(".gz"):
            with gzip.open(path, "rt", encoding="utf-8") as f:
                return cls.from_dict(json.load(f))
        return cls.from_dict(json.loads(Path(path).read_text(encoding="utf-8")))
