"""Keypoints -> exercise signal -> smoothed -> reps."""

from __future__ import annotations

from dataclasses import dataclass, replace

import numpy as np

from gymvision.counter import Rejected, Rep, RepCounter
from gymvision.exercises import ExerciseConfig
from gymvision.filters import smooth_signal
from gymvision.keypoints import KP, KeypointSequence
from gymvision.signals import SIDES, compute_signal, median_torso_tilt, side_signal


@dataclass(frozen=True)
class CountResult:
    exercise: str
    reps: tuple[Rep, ...]  # full and partial reps, in order
    rejected: tuple[Rejected, ...] = ()

    @property
    def count(self) -> int:
        """Full reps only. Partial reps are reported by partial_count and never added here."""
        return sum(1 for r in self.reps if not r.partial)

    @property
    def partial_count(self) -> int:
        return sum(1 for r in self.reps if r.partial)


def exercise_signal(seq: KeypointSequence, exercise: ExerciseConfig) -> np.ndarray:
    raw = compute_signal(seq, exercise.signal, exercise.min_conf)
    return smooth_signal(seq.t, raw, exercise.smoothing.min_cutoff, exercise.smoothing.beta)


def bar_drift(seq: KeypointSequence, t_start: float, t_end: float, min_conf: float, joint: str = "wrist") -> float:
    """Sideways travel of the bar between t_start and t_end, in torso lengths.

    The bar is tracked by `joint`, the joint that carries it in a side view: the wrist when the hands
    hold it (deadlift), the shoulder when it sits on the back (squat; the hands behind the head are
    barely visible and their x is noise). A side is usable when its joint, shoulder and hip are
    visible in at least half the frames (and in at least 3). Of the usable sides, the one whose joint
    has the higher median confidence is used. Returns nan when no side is usable, so an unseen joint
    never rejects a rep. Travel is the robust range (95th minus 5th percentile), so a single bad
    detection does not count as drift.
    """
    window = seq.kps[(seq.t >= t_start) & (seq.t <= t_end)]
    best: tuple[float, str, np.ndarray] | None = None
    for side in ("left", "right"):
        idx = [KP[f"{side}_{joint}"], KP[f"{side}_shoulder"], KP[f"{side}_hip"]]
        visible = np.all(window[:, idx, 2] >= min_conf, axis=1)
        if visible.sum() < max(3, 0.5 * len(window)):
            continue
        joint_conf = float(np.median(window[visible, KP[f"{side}_{joint}"], 2]))
        if best is None or joint_conf > best[0]:
            best = (joint_conf, side, visible)
    if best is None:
        return float("nan")
    _, side, visible = best
    pts = window[visible]
    x = pts[:, KP[f"{side}_{joint}"], 0]
    torso = float(np.median(np.linalg.norm(pts[:, KP[f"{side}_shoulder"], :2] - pts[:, KP[f"{side}_hip"], :2], axis=1)))
    spread = float(np.percentile(x, 95) - np.percentile(x, 5))
    return spread / torso if torso > 0 else float("nan")


def posture_rejection(kps: np.ndarray, exercise: ExerciseConfig) -> str | None:
    """Why a rep, whose frames' 2D side keypoints are `kps` ((T, 26, 3)), was not done in the posture the exercise
    needs, or None when it was.

    None too when the exercise has no posture rule, or no frame shows a torso (an unseen torso keeps the rep). The rep
    counts when its median torso tilt from vertical is at least exercise.min_torso_tilt (at exactly it: counts).
    """
    if exercise.min_torso_tilt is None or len(kps) == 0:
        return None
    tilt = median_torso_tilt(kps, exercise.min_conf)
    if tilt >= exercise.min_torso_tilt or np.isnan(tilt):
        return None
    return f"torso {tilt:.0f}° from vertical (needs ≥ {exercise.min_torso_tilt:g}°): not a {exercise.name.lower()}"


# min_top_elbow_angle looks at this many seconds up to a rep's t_end: a press's wrists crossing rest_threshold on the
# way to lockout. Once (side camera, 49 presses, live-like pose) the better arm read 127-170 deg
# there; a lifter walking up to the camera after racking the bar, counted a press, read 3-10.
TOP_SECONDS = 0.25


def arm_rejection(kps: np.ndarray, exercise: ExerciseConfig) -> str | None:
    """Why a rep whose frames' 2D side keypoints up to its end over TOP_SECONDS are `kps` ((T, 26, 3)) did not
    straighten an arm at the top, or None when it did.

    None too when the exercise has no such rule (min_top_elbow_angle) or neither elbow angle is seen (an unseen arm
    keeps the rep). The better arm counts: the median elbow angle of each arm seen, then the larger.
    """
    if exercise.min_top_elbow_angle is None or len(kps) == 0:
        return None
    angles = []
    for side in SIDES:
        angle = side_signal(kps, "elbow_angle", side, exercise.min_conf)
        if np.isfinite(angle).any():
            angles.append(float(np.nanmedian(angle)))
    if not angles or max(angles) >= exercise.min_top_elbow_angle:
        return None
    return (
        f"elbows at {max(angles):.0f}° as the wrists reached the top (needs ≥ {exercise.min_top_elbow_angle:g}°): "
        "the arms were not straightened"
    )


def hands_rejection(kps: np.ndarray, exercise: ExerciseConfig) -> str | None:
    """Why a rep whose frames' 2D side keypoints are `kps` ((T, 26, 3)) was not done with the hands up at the bar, or
    None when it was.

    None too when the exercise has no such rule (min_wrist_height) or no wrist is seen (hands behind the head are often
    hidden: an unseen hand keeps the rep). Per frame the higher of the hands seen counts (wrist_height: above the
    shoulder in torso lengths), then the median over the rep.
    """
    if exercise.min_wrist_height is None or len(kps) == 0:
        return None
    heights = np.stack([side_signal(kps, "wrist_height", side, exercise.min_conf) for side in SIDES])
    seen = ~np.isnan(heights).all(axis=0)
    if not seen.any():
        return None
    height = float(np.median(np.nanmax(heights[:, seen], axis=0)))
    if height >= exercise.min_wrist_height:
        return None
    return (
        f"hands at {height:+.2f} torso lengths from the shoulders (needs ≥ {exercise.min_wrist_height:g}): "
        f"not holding the bar for a {exercise.name.lower()}"
    )


def count_reps(seq: KeypointSequence, exercise: ExerciseConfig) -> CountResult:
    counter = RepCounter(exercise.counter)
    for t, value in zip(seq.t, exercise_signal(seq, exercise)):
        counter.update(float(t), float(value))
    kept: list[Rep] = []
    rejected = list(counter.rejected)
    for rep in counter.reps:
        reason = posture_rejection(seq.kps[(seq.t >= rep.t_start) & (seq.t <= rep.t_end)], exercise)
        if reason is None:
            reason = arm_rejection(seq.kps[(seq.t >= rep.t_end - TOP_SECONDS) & (seq.t <= rep.t_end)], exercise)
        if reason is None:
            reason = hands_rejection(seq.kps[(seq.t >= rep.t_start) & (seq.t <= rep.t_end)], exercise)
        if reason is not None:
            rejected.append(Rejected(rep.t_start, rep.t_end, reason, "posture"))
            continue
        if exercise.max_bar_drift is not None:
            drift = bar_drift(seq, rep.t_start, rep.t_end, exercise.min_conf, exercise.drift_joint)
            if drift > exercise.max_bar_drift:  # nan (joint not visible) compares False: keep
                reason = f"bar ({exercise.drift_joint}) drifted {drift:.2f} torso lengths sideways"
                rejected.append(Rejected(rep.t_start, rep.t_end, reason, "bar_drift"))
                continue
        kept.append(replace(rep, index=len(kept) + 1))
    rejected.sort(key=lambda r: r.t_start)
    return CountResult(exercise=exercise.slug, reps=tuple(kept), rejected=tuple(rejected))
