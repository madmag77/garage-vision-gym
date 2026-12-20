"""Synthetic keypoint data for tests: one limb arranged so a chosen signal follows a given curve."""

from __future__ import annotations

import numpy as np

from gymvision.keypoints import KP, N_KEYPOINTS, KeypointSequence
from gymvision.signals import ANGLE_SIGNALS

LIMB_PX = 200.0
CENTER = np.array([500.0, 800.0])


# The fastest rep cycle (rep_profile's rep_seconds) a synthetic "fast set" uses, where an exercise's min_rep_seconds
# rules out the 1.2 s default: the bench's 1.0 s minimum (exercises.yaml) measures a 1.2 s cycle as 0.85 s, faster
# than any real press (1.44 s and up, measured the same way).
FASTEST_REP_SECONDS = {"bench_press": 1.6}


def fast_rep_seconds(slug: str, rep_seconds: float) -> float:
    """rep_seconds, or the exercise's fastest realistic cycle if that is slower."""
    return max(rep_seconds, FASTEST_REP_SECONDS.get(slug, 0.0))


def rep_profile(
    n_reps: int,
    rest: float,
    far: float,
    rep_seconds: float = 2.0,
    hold_seconds: float = 1.0,
    fps: float = 30.0,
    start_at_far: bool = False,
) -> tuple[np.ndarray, np.ndarray]:
    """Signal that holds, then does n_reps smooth rest -> far -> rest cycles with holds in between.

    With start_at_far the signal first holds at `far` and rises to `rest` (like a deadlift or press
    starting from the bottom) before the cycles.
    """
    n_rep = int(round(rep_seconds * fps))
    n_hold = int(round(hold_seconds * fps))
    parts = [np.full(n_hold, float(far if start_at_far else rest))]
    if start_at_far:
        half = n_rep // 2
        u = np.arange(half) / half
        parts.append(far + (rest - far) * (1 - np.cos(np.pi * u)) / 2)
        parts.append(np.full(n_hold, float(rest)))
    u = np.arange(n_rep) / n_rep
    cycle = rest - (rest - far) * (1 - np.cos(2 * np.pi * u)) / 2
    for _ in range(n_reps):
        parts.append(cycle)
        parts.append(np.full(n_hold, float(rest)))
    values = np.concatenate(parts)
    return np.arange(len(values)) / fps, values


def sequence_for_signal(
    name: str,
    t: np.ndarray,
    values: np.ndarray,
    side: str = "left",
    conf: float = 0.9,
    other_conf: float = 0.1,
    noise_px: float = 0.0,
    seed: int = 0,
) -> KeypointSequence:
    """A KeypointSequence whose `name` signal on `side` equals `values` (before noise)."""
    t = np.asarray(t, dtype=float)
    values = np.asarray(values, dtype=float)
    n = len(t)
    kps = np.zeros((n, N_KEYPOINTS, 3))
    kps[:, :, :2] = 50.0
    kps[:, :, 2] = other_conf
    if name in ANGLE_SIGNALS:
        a, b, c = (KP[f"{side}_{part}"] for part in ANGLE_SIGNALS[name])
        theta = np.radians(values)
        kps[:, b, :2] = CENTER
        kps[:, a, 0] = CENTER[0]
        kps[:, a, 1] = CENTER[1] - LIMB_PX
        kps[:, c, 0] = CENTER[0] + LIMB_PX * np.sin(theta)
        kps[:, c, 1] = CENTER[1] - LIMB_PX * np.cos(theta)
        idx = [a, b, c]
    elif name == "wrist_height":
        s, w, h = KP[f"{side}_shoulder"], KP[f"{side}_wrist"], KP[f"{side}_hip"]
        kps[:, s, :2] = CENTER
        kps[:, h, 0] = CENTER[0]
        kps[:, h, 1] = CENTER[1] + LIMB_PX
        kps[:, w, 0] = CENTER[0] + 20.0
        kps[:, w, 1] = CENTER[1] - values * LIMB_PX
        idx = [s, w, h]
    else:
        raise ValueError(f"unknown signal {name!r}")
    kps[:, idx, 2] = conf
    if noise_px:
        rng = np.random.default_rng(seed)
        kps[:, idx, :2] += rng.normal(0.0, noise_px, (n, len(idx), 2))
    return KeypointSequence(t=t, kps=kps, width=1080, height=1920, source="synthetic")


def lay_down(seq: KeypointSequence, sides: tuple[str, ...] = ("left", "right")) -> KeypointSequence:
    """Lay a wrist_height body down (lying lifts: the bench's min_torso_tilt): each side's hip moved from below its
    shoulder to beside it, at the same distance. wrist_height is the rise over the shoulder-hip distance, so the signal
    does not change; the torso tilt goes from 0 to 90 degrees."""
    for side in sides:
        s, h = KP[f"{side}_shoulder"], KP[f"{side}_hip"]
        length = np.linalg.norm(seq.kps[:, h, :2] - seq.kps[:, s, :2], axis=1)
        seq.kps[:, h, 0] = seq.kps[:, s, 0] + length
        seq.kps[:, h, 1] = seq.kps[:, s, 1]
    return seq


def alternating_profile(
    reps_per_arm: int,
    rest: float,
    far: float,
    rep_seconds: float = 1.6,
    hold_seconds: float = 0.4,
    tail_seconds: float = 0.0,
    fps: float = 30.0,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(t, left, right) signals of alternating one-arm reps (curls: left, right, left, ...): each arm does a smooth
    rest -> far -> rest cycle in its turn and holds at rest while the other arm works; then `tail_seconds` at rest."""
    n_rep, n_hold = int(round(rep_seconds * fps)), int(round(hold_seconds * fps))
    u = np.arange(n_rep) / n_rep
    cycle = rest - (rest - far) * (1 - np.cos(2 * np.pi * u)) / 2
    still = np.full(n_rep, float(rest))
    hold = np.full(n_hold, float(rest))
    left, right = [hold], [hold]
    for _ in range(reps_per_arm):
        for mine, other in ((left, right), (right, left)):
            mine += [cycle, hold]
            other += [still, hold]
    tail = np.full(int(round(tail_seconds * fps)), float(rest))
    left_v, right_v = np.concatenate([*left, tail]), np.concatenate([*right, tail])
    return np.arange(len(left_v)) / fps, left_v, right_v


ARM = ("shoulder", "elbow", "wrist")


def one_arm_row_both_sides(walk_seconds: float = 8.0) -> KeypointSequence:
    """5 reps with the left arm, `walk_seconds` walking round, 5 reps with the right arm. While the right arm rows,
    the resting left arm is still seen, less confidently, as in the real recording."""
    t1, left = rep_profile(5, rest=165, far=75)
    first = sequence_for_signal("elbow_angle", t1, left, side="left", noise_px=1.0)
    n_walk = int(walk_seconds * 30)
    walk = sequence_for_signal("elbow_angle", np.arange(n_walk) / 30.0, np.full(n_walk, 165.0), side="left", conf=0.5,
                               other_conf=0.5)  # fmt: skip
    t2, right = rep_profile(5, rest=165, far=75)
    second = sequence_for_signal("elbow_angle", t2, right, side="right", noise_px=1.0)
    resting = sequence_for_signal("elbow_angle", t2, np.full(len(t2), 160.0), side="left", conf=0.4)
    arm = [KP[f"left_{j}"] for j in ARM]
    second.kps[:, arm] = resting.kps[:, arm]
    n_tail = 9 * 30  # standing after the last rep: the set ends 8 s later
    tail = sequence_for_signal("elbow_angle", np.arange(n_tail) / 30.0, np.full(n_tail, 165.0), side="right")
    parts = [first, walk, second, tail]
    t = np.arange(sum(len(p) for p in parts)) / 30.0
    return KeypointSequence(t=t, kps=np.concatenate([p.kps for p in parts]), width=1080, height=1920)
