"""Per-frame exercise signals computed from 2D side-view keypoints."""

from __future__ import annotations

import numpy as np

from gymvision.geometry import angle_deg
from gymvision.keypoints import KP, KeypointSequence

ANGLE_SIGNALS: dict[str, tuple[str, str, str]] = {
    "knee_angle": ("hip", "knee", "ankle"),
    "hip_angle": ("shoulder", "hip", "knee"),
    "elbow_angle": ("shoulder", "elbow", "wrist"),
}
SIGNALS: tuple[str, ...] = (*ANGLE_SIGNALS, "wrist_height")
SIDES = ("left", "right")
# A side valid in fewer than this fraction of the other side's valid frames is never chosen for its
# confidence: it is mostly hidden (the far side in a side view), and choosing it would switch to the
# other side in every frame it drops out.
MIN_COVERAGE_RATIO = 0.5


def _side_value(kps: np.ndarray, name: str, side: str) -> tuple[np.ndarray, np.ndarray]:
    """(value, confidence) per frame for one body side; confidence is -1 where the value is NaN.

    kps is (T, 26, 3) 2D keypoints [x, y, conf] in pixels (image y points down) or (T, 26, 4) 3D keypoints
    [x, y, z, conf] in metres (z points up). Angles are the same in both; wrist height is measured along "up".
    """
    dims = kps.shape[-1] - 1
    if name in ANGLE_SIGNALS:
        idx = [KP[f"{side}_{part}"] for part in ANGLE_SIGNALS[name]]
        pts = kps[:, idx, :]
        value = angle_deg(pts[:, 0, :dims], pts[:, 1, :dims], pts[:, 2, :dims])
    else:  # wrist_height
        idx = [KP[f"{side}_shoulder"], KP[f"{side}_wrist"], KP[f"{side}_hip"]]
        pts = kps[:, idx, :]
        shoulder, wrist, hip = pts[:, 0, :dims], pts[:, 1, :dims], pts[:, 2, :dims]
        torso = np.linalg.norm(shoulder - hip, axis=-1)
        rise = shoulder[:, 1] - wrist[:, 1] if dims == 2 else wrist[:, 2] - shoulder[:, 2]
        with np.errstate(invalid="ignore", divide="ignore"):
            value = rise / torso
        value = np.where(torso > 0, value, np.nan)
    conf = np.nan_to_num(pts[:, :, -1].min(axis=1), nan=-1.0)
    conf = np.where(np.isnan(value), -1.0, conf)  # e.g. a collapsed limb: confident but undefined
    return value, conf


def side_signal(kps: np.ndarray, name: str, side: str, min_conf: float = 0.3) -> np.ndarray:
    """One body side's signal per frame of (T, 26, 3|4) keypoints; NaN where its joints are under min_conf or the
    value is undefined (form checks measure the rep's working side)."""
    value, conf = _side_value(kps, name, side)
    return np.where(conf >= min_conf, value, np.nan)


def torso_tilt(kps: np.ndarray, min_conf: float = 0.3) -> np.ndarray:
    """Torso tilt from vertical per frame, in degrees (0 upright, 90 horizontal; unsigned), from (T, 26, 3) 2D
    keypoints of an upright side view (image y points down): the angle of the hip to shoulder vector against image up.

    Only a side whose shoulder AND hip both have conf >= min_conf gives a vector: with both sides complete, the vector
    runs between the midpoints; with one, along that side. A shoulder with only the other side's hip is never joined
    (that vector would not be the torso), so the frame is NaN, as it is with nobody in it."""
    pairs = [(KP[f"{side}_shoulder"], KP[f"{side}_hip"]) for side in SIDES]
    shoulder = kps[:, [s for s, _ in pairs], :]
    hip = kps[:, [h for _, h in pairs], :]
    with np.errstate(invalid="ignore"):
        ok = (shoulder[:, :, 2] >= min_conf) & (hip[:, :, 2] >= min_conf)  # NaN compares False
    n = ok.sum(axis=1)
    mids = []
    for pts in (shoulder, hip):
        total = np.where(ok[:, :, None], pts[:, :, :2], 0.0).sum(axis=1)
        with np.errstate(invalid="ignore", divide="ignore"):
            mids.append(np.where(n[:, None] > 0, total / n[:, None], np.nan))
    v = mids[0] - mids[1]  # hip -> shoulder
    with np.errstate(invalid="ignore"):
        tilt = np.degrees(np.arctan2(np.abs(v[:, 0]), -v[:, 1]))
    return np.where(np.hypot(v[:, 0], v[:, 1]) > 0, tilt, np.nan)


def median_torso_tilt(kps: np.ndarray, min_conf: float = 0.3) -> float:
    """Median of torso_tilt over the frames that have a torso; NaN when none does."""
    tilt = torso_tilt(kps, min_conf)
    tilt = tilt[~np.isnan(tilt)]
    return float(np.median(tilt)) if len(tilt) else float("nan")


def compute_signal(seq: KeypointSequence, name: str, min_conf: float = 0.3) -> np.ndarray:
    """Signal per frame from one body side; NaN where neither side is valid.

    A side is valid in a frame when its joints reach min_conf and its value is defined. The side is
    chosen ONCE for the whole sequence. If one side is valid in fewer than MIN_COVERAGE_RATIO times
    as many frames as the other, the other side is chosen. Otherwise (their counts are within a
    factor of 2) it is the one with the higher median confidence over the frames where both sides are
    valid (left on a tie). Choosing per frame would flip between the two sides whenever their
    confidences are close. Frames where the chosen side is invalid fall back to the other side.

    This is an offline choice (it looks at the whole sequence). Live counting uses side_values per frame and
    SideSelector, which keeps its side until the other one is clearly better for a while.
    """
    if name not in SIGNALS:
        raise ValueError(f"unknown signal {name!r}; expected one of {SIGNALS}")
    values, confs = zip(*(_side_value(seq.kps, name, side) for side in SIDES))
    valid = [c >= min_conf for c in confs]
    counts = [int(v.sum()) for v in valid]
    both = valid[0] & valid[1]
    if min(counts) < MIN_COVERAGE_RATIO * max(counts):
        first = int(counts[1] > counts[0])
    else:
        first = 1 if both.any() and np.median(confs[1][both]) > np.median(confs[0][both]) else 0
    second = 1 - first
    fallback = np.where(valid[second], values[second], np.nan)
    return np.where(valid[first], values[first], fallback)


def side_values(kps: np.ndarray, name: str) -> dict[str, tuple[float, float]]:
    """One frame's signal for each body side: {"left": (value, conf), "right": (value, conf)}.

    kps is one frame: (26, 3) 2D or (26, 4) 3D keypoints (see _side_value). conf is -1 where the value is undefined.
    """
    if name not in SIGNALS:
        raise ValueError(f"unknown signal {name!r}; expected one of {SIGNALS}")
    frame = np.asarray(kps, dtype=float)[None]
    out = {}
    for side in SIDES:
        value, conf = _side_value(frame, name, side)
        out[side] = (float(value[0]), float(conf[0]))
    return out


class SideSelector:
    """Causal, sticky choice of the body side to count from, for a live stream.

    On the first frame where a side is valid (confidence >= min_conf) it takes the more confident valid side (left on a
    tie). After that the side changes only when the other side has been better for `switch_seconds` in a row: valid
    while the current side is not, or more confident by more than `margin`. A lifter who turns round (a one-arm row done
    on the other side, now facing the other way) is followed within about switch_seconds; a far side that scores
    higher for a moment is not. update() takes confidences with -1 for a side whose value is undefined.
    """

    def __init__(self, min_conf: float = 0.3, switch_seconds: float = 1.0, margin: float = 0.1) -> None:
        self.min_conf = min_conf
        self.switch_seconds = switch_seconds
        self.margin = margin
        self.side: str | None = None
        self._better_since: float | None = None

    def reset(self) -> None:
        self.side = None
        self._better_since = None

    def update(self, t: float, confs: dict[str, float]) -> str | None:
        valid = {s: confs[s] >= self.min_conf for s in SIDES}
        if self.side is None:
            if not any(valid.values()):
                return None
            self.side = max(SIDES, key=lambda s: (valid[s], confs[s], s == "left"))
            return self.side
        other = "right" if self.side == "left" else "left"
        better = valid[other] and (not valid[self.side] or confs[other] > confs[self.side] + self.margin)
        if not better:
            self._better_since = None
        elif self._better_since is None:
            self._better_since = t
        elif t - self._better_since >= self.switch_seconds:
            self.side, self._better_since = other, None
        return self.side
