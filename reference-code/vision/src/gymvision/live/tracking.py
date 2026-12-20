"""Following the lifter when other people are in the frame."""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from gymvision.keypoints import KP

FOOT_JOINTS = ("left_ankle", "right_ankle", "left_heel", "right_heel")
TORSO_JOINTS = ("nose", "left_shoulder", "right_shoulder", "left_hip", "right_hip")
MIN_TORSO_JOINTS = 3  # fewer seen in both frames say nothing about who it is


@dataclass(frozen=True)
class _Person:
    index: int
    center: np.ndarray  # median of the confident keypoints
    size: float  # diagonal of the box of the confident keypoints
    feet: np.ndarray  # mean of the confident foot keypoints, else the bottom centre of the box


def _people(keypoints, scores, min_conf: float) -> list[_Person]:
    kps = np.asarray(keypoints, dtype=float)
    sc = np.asarray(scores, dtype=float)
    if kps.ndim != 3:
        return []
    feet_idx = [KP[name] for name in FOOT_JOINTS]
    out = []
    for i in range(kps.shape[0]):
        good = (sc[i] >= min_conf) & np.isfinite(kps[i]).all(axis=1)
        if good.sum() < 3:
            continue
        pts = kps[i][good]
        lo, hi = pts.min(axis=0), pts.max(axis=0)
        foot = [j for j in feet_idx if good[j]]
        feet = kps[i][foot].mean(axis=0) if foot else np.array([(lo[0] + hi[0]) / 2, hi[1]])
        out.append(_Person(i, np.median(pts, axis=0), float(np.linalg.norm(hi - lo)), feet))
    return out


class MainPersonTracker:
    """Picks the lifter among the people pose found, frame by frame.

    While the lifter is followed (seen within the last `lost_seconds`), the person whose centre is nearest the lifter's
    last centre is taken if that centre, and their feet, are within `max_jump` of the lifter's size from the lifter's
    last ones, and their size is within `max_size_change` of the lifter's; otherwise nobody is taken. So someone
    walking past, even closer to the camera and bigger, does not take over, also not while they hide the lifter
    (their feet are in front of the lifter's and they look bigger).

    The same torso overrules that: a person whose nose, shoulders and hips (those seen both times, at least
    MIN_TORSO_JOINTS) are all within `max_torso_jump` of the lifter's size from where the lifter's were is the lifter,
    whatever the feet and size say. Once, the plates of a deadlift hid the feet; the guessed ones jumped by up
    to 0.55 of the body's size between frames (and the box's size with them), so up to 11% of a set's frames were thrown
    away, up to 1 s in a row; replayed with small variations, that lost 1-2% of good reps (return_not_seen), the likely
    cause of one missed live that day. On those frames no torso joint moved more than 0.11. Someone hiding
    the lifter is nearer the camera: bigger, so their joints cannot all lie on the lifter's.

    When nobody is followed (the start, or the lifter left), the person whose feet are nearest the lifting spot is
    taken. `spot` is that floor point in the image, as fractions of width and height; a passer-by between the camera and
    the spot has their feet lower in the image.
    """

    def __init__(
        self,
        spot: tuple[float, float] = (0.5, 0.7),
        min_conf: float = 0.3,
        max_jump: float = 0.25,
        lost_seconds: float = 1.0,
        max_size_change: float = 0.3,
        max_torso_jump: float = 0.15,
    ) -> None:
        self.spot = spot
        self.min_conf = min_conf
        self.max_jump = max_jump
        self.max_size_change = max_size_change
        self.max_torso_jump = max_torso_jump
        self.lost_seconds = lost_seconds
        self.reset()

    def reset(self) -> None:
        self._center: np.ndarray | None = None
        self._feet: np.ndarray | None = None
        self._torso = np.full((len(TORSO_JOINTS), 2), np.nan)  # NaN where not seen
        self._size = 0.0
        self._t_last = -math.inf

    def select(self, t: float, keypoints, scores, width: int, height: int) -> np.ndarray | None:
        """The lifter as (26, 3) [x, y, conf], or None."""
        people = _people(keypoints, scores, self.min_conf)
        if not people:
            return None
        if self._center is not None and t - self._t_last <= self.lost_seconds:
            best = min(people, key=lambda p: float(np.linalg.norm(p.center - self._center)))
            reach = self.max_jump * max(self._size, 1.0)
            ratio = best.size / max(self._size, 1.0)
            moved = (
                np.linalg.norm(best.center - self._center) > reach
                or np.linalg.norm(best.feet - self._feet) > reach
                or not 1.0 / (1.0 + self.max_size_change) <= ratio <= 1.0 + self.max_size_change
            )
            if moved and not self._same_torso(self._torso_of(keypoints, scores, best.index)):
                return None
        else:
            spot = np.array([self.spot[0] * width, self.spot[1] * height])
            best = min(people, key=lambda p: float(np.linalg.norm(p.feet - spot)))
        self._center, self._feet, self._size, self._t_last = best.center, best.feet, best.size, t
        self._torso = self._torso_of(keypoints, scores, best.index)
        kps = np.asarray(keypoints, dtype=float)[best.index]
        sc = np.asarray(scores, dtype=float)[best.index]
        return np.concatenate([kps, sc[:, None]], axis=1)

    def _torso_of(self, keypoints, scores, index: int) -> np.ndarray:
        """The person's TORSO_JOINTS, (5, 2) in pixels; NaN for one not seen."""
        joints = [KP[name] for name in TORSO_JOINTS]
        torso = np.array(np.asarray(keypoints, dtype=float)[index][joints])
        torso[~(np.asarray(scores, dtype=float)[index][joints] >= self.min_conf)] = np.nan
        return torso

    def _same_torso(self, torso: np.ndarray) -> bool:
        jumps = np.linalg.norm(torso - self._torso, axis=1)
        jumps = jumps[np.isfinite(jumps)]
        return len(jumps) >= MIN_TORSO_JOINTS and bool(jumps.max() <= self.max_torso_jump * max(self._size, 1.0))
