"""Versioned calibration files (JSON) in /data/gym-app/calibration, and which one is active.

Files are never overwritten: every calibration (and every change to one, like a new time offset) gets a new id. The
`active` file names the one in use. M3 imports these files into the `calibrations` table (see the M2 plan, Task 16).
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np

from gymvision.calib.board import BoardSpec
from gymvision.calib.extrinsics import Extrinsics, check_extrinsics
from gymvision.calib.intrinsics import Intrinsics, check_intrinsics
from gymvision.fusion.camera import CameraModel

FORMAT = "gym-app.calibration"
VERSION = 1
ACTIVE = "active"
# side-camera axes (x right, y down, z forward) -> levelled frame (x right, y forward, z up); the cameras are level
LEVEL_FROM_SIDE = np.array([[1.0, 0.0, 0.0], [0.0, 0.0, 1.0], [0.0, -1.0, 0.0]])
FRAME_NOTE = "side camera frame levelled: x right, y forward (away from the side camera), z up; metres"


def _stamp(now: datetime) -> tuple[str, str]:
    """(id, created_at) to the millisecond: two versions saved in the same second (a calibration and its time offset,
    `calibrate timesync` right after `calibrate extrinsics`) get different files."""
    now = now.astimezone(UTC)
    ms = f"{now.microsecond // 1000:03d}"
    return now.strftime("%Y%m%dT%H%M%S") + ms + "Z", now.strftime("%Y-%m-%dT%H:%M:%S.") + ms + "Z"


def _parse_stamp(created_at: str) -> datetime:
    return datetime.strptime(created_at, "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=UTC)


@dataclass(frozen=True, eq=False)
class Calibration:
    id: str
    created_at: str
    board: BoardSpec
    intrinsics: dict[str, Intrinsics]
    extrinsics: dict[str, tuple[np.ndarray, np.ndarray]]  # camera -> (R, t), levelled frame -> camera
    extrinsics_rms_px: float
    pairs: int
    time_offset_s: dict[str, float] = field(default_factory=lambda: {"side": 0.0, "front": 0.0})
    problems: tuple[str, ...] = ()
    reference_images: dict[str, str] = field(default_factory=dict)

    @property
    def passed(self) -> bool:
        return not self.problems

    @property
    def reprojection_error(self) -> float:
        return self.extrinsics_rms_px

    def cameras(self) -> dict[str, CameraModel]:
        return {
            name: CameraModel(name, intr.K, intr.dist, *self.extrinsics[name], intr.size)
            for name, intr in self.intrinsics.items()
        }

    def with_time_offset(self, camera: str, seconds: float, now: datetime | None = None) -> Calibration:
        now = now or datetime.now(UTC)
        earliest = _parse_stamp(self.created_at) + timedelta(milliseconds=1)
        new_id, created_at = _stamp(max(now, earliest))  # a new version is always a new, later id
        return replace(self, id=new_id, created_at=created_at, time_offset_s={**self.time_offset_s, camera: seconds})

    def to_dict(self) -> dict:
        return {
            "format": FORMAT,
            "version": VERSION,
            "id": self.id,
            "created_at": self.created_at,
            "reprojection_error": round(float(self.extrinsics_rms_px), 4),
            "intrinsics": {name: intr.to_dict() for name, intr in self.intrinsics.items()},
            "extrinsics": {
                "frame": FRAME_NOTE,
                "cameras": {name: {"R": R.tolist(), "t": t.tolist()} for name, (R, t) in self.extrinsics.items()},
                "rms_px": round(float(self.extrinsics_rms_px), 4),
                "pairs": int(self.pairs),
                "time_offset_s": dict(self.time_offset_s),
            },
            "board": self.board.to_dict(),
            "quality": {"passed": self.passed, "problems": list(self.problems)},
            "reference_images": dict(self.reference_images),
        }

    @classmethod
    def from_dict(cls, d: dict) -> Calibration:
        if d.get("format") != FORMAT or d.get("version") != VERSION:
            raise ValueError(f"not a version {VERSION} {FORMAT} file: {d.get('format')!r} v{d.get('version')!r}")
        ext = d["extrinsics"]
        return cls(
            id=d["id"],
            created_at=d["created_at"],
            board=BoardSpec.from_dict(d["board"]),
            intrinsics={name: Intrinsics.from_dict(name, i) for name, i in d["intrinsics"].items()},
            extrinsics={
                name: (np.array(c["R"], dtype=float), np.array(c["t"], dtype=float))
                for name, c in ext["cameras"].items()
            },
            extrinsics_rms_px=float(ext["rms_px"]),
            pairs=int(ext["pairs"]),
            time_offset_s={k: float(v) for k, v in ext["time_offset_s"].items()},
            problems=tuple(d["quality"]["problems"]),
            reference_images=dict(d.get("reference_images", {})),
        )

    def path_in(self, directory: str | Path) -> Path:
        return Path(directory) / f"calibration-{self.id}.json"

    def save(self, directory: str | Path) -> Path:
        path = self.path_in(directory)
        if path.exists():
            raise FileExistsError(f"{path} exists; calibrations are never overwritten")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(self.to_dict(), indent=2))
        return path


def build_calibration(
    side: Intrinsics,
    front: Intrinsics,
    ext: Extrinsics,
    board: BoardSpec,
    created_at: datetime | None = None,
    reference_images: dict[str, str] | None = None,
) -> Calibration:
    """Both cameras in the levelled side-camera frame, with the quality gate's verdict."""
    cid, stamp = _stamp(created_at or datetime.now(UTC))
    R_side = LEVEL_FROM_SIDE.T
    problems = (
        [f"side: {p}" for p in check_intrinsics(side)]
        + [f"front: {p}" for p in check_intrinsics(front)]
        + check_extrinsics(ext)
    )
    return Calibration(
        id=cid,
        created_at=stamp,
        board=board,
        intrinsics={"side": side, "front": front},
        extrinsics={"side": (R_side, np.zeros(3)), "front": (ext.R @ R_side, np.asarray(ext.t, dtype=float))},
        extrinsics_rms_px=ext.rms_px,
        pairs=ext.pairs,
        problems=tuple(problems),
        reference_images=dict(reference_images or {}),
    )


def load_calibration(path: str | Path) -> Calibration:
    return Calibration.from_dict(json.loads(Path(path).read_text()))


def activate(directory: str | Path, path: str | Path, force: bool = False) -> None:
    """Make `path` the calibration in use (atomically). A calibration that failed its quality gate needs force."""
    cal = load_calibration(path)
    if not cal.passed and not force:
        raise ValueError(f"{path} failed the quality gate ({'; '.join(cal.problems)}); use force to activate anyway")
    directory = Path(directory)
    tmp = directory / f".{ACTIVE}.tmp"
    tmp.write_text(Path(path).name + "\n")
    os.replace(tmp, directory / ACTIVE)


def load_active(directory: str | Path) -> Calibration | None:
    pointer = Path(directory) / ACTIVE
    if not pointer.exists():
        return None
    return load_calibration(Path(directory) / pointer.read_text().strip())
