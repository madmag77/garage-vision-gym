"""The measuring words of form checks (checks.py), evaluated on the side camera's 2D keypoints around a rep.

Every value is measured on the rep's working side where the quantity is one-sided (angles, wrist height);
torso_tilt uses the torso of both sides as signals.torso_tilt does. A frame with nobody in it, or without the joints
a quantity needs at min_conf, is NaN and skipped. A value that cannot be measured is None, and core does not judge
it."""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from gymvision.checks import CheckDef, Measure
from gymvision.keypoints import KP
from gymvision.signals import ANGLE_SIGNALS, SIDES, side_signal, torso_tilt

# A quantity at a moment is the median over the frames this many either side of the frame nearest that moment (7
# frames, about 0.23 s at 30 fps); a nearest frame more than 1.5 frame intervals away means no value.
WINDOW_FRAMES = 3
# `over` reads a rolling median over this many frames either side (5 frames), so one spiking frame of the pose model
# does not make an extreme.
SMOOTH_FRAMES = 2
TAKE = {"max": np.max, "min": np.min, "median": np.median}
# bar_off_floor: the floor is the wrist's height in the FLOOR_SECONDS before t_start, but not before
# PREV_DESCENT_SECONDS after the previous pull's t_end (prev_end): its FLOOR_PERCENTILE, from at least FLOOR_MIN_FRAMES
# frames. The bar is off it once the wrist (a rolling median over SMOOTH_FRAMES either side) is more than
# BAR_OFF_MARGIN torso lengths above. On the recorded deadlifts (side camera, about 250 px of torso) the wrist sat
# flat at the floor before t_start, began rising 0.6-1.1 s before t_start and was at knee height about 0.25 s before
# it. A low percentile keeps the floor at the set-up, not at a bar on its way up or down; the margin is about 12 px.
# The bar often creeps up by about the margin as the slack comes out, with the torso tipping just then, so one jittery
# frame back inside the margin moved bar_off_floor 0.1 s later and took 3-5 degrees off hips_first: hence the median.
FLOOR_SECONDS = 3.0
FLOOR_PERCENTILE = 10.0
FLOOR_MIN_FRAMES = 5
BAR_OFF_MARGIN = 0.05
# The previous pull's t_end (the hip angle back under rest_threshold) comes with the bar still about knee high: on the
# recorded deadlifts it was 0.75-0.96 torso lengths above the floor then, 0.51 (at most 0.63) 0.3 s later, and on
# the floor 0.66-1.0 s later. With a short rest, a 3 s floor window reached back into that lowering (and the lockout
# before it), read the floor too high, put bar_off_floor in the middle of the rise and hips_first near 0. The window
# starts this long after prev_end: the lowering left in it is a minority of its frames, which the low percentile
# ignores. Later would miss the floor of a touch-and-go pull, whose bar is down 0.4 s after t_end when lowered fast
# (tests/test_live_checks.py) and leaves the floor 0.6 s before t_start. On those deadlifts spliced to 2 s rests, this
# kept hips_first within 0.6 deg on average (at most 3) of the full rests; at 0.5 s, 0.7 (at most 4).
PREV_DESCENT_SECONDS = 0.3
DERIVED_MOMENTS = ("bar_off_floor", "bar_at_knee", "bar_on_floor")


# shoulder_roll: how far the working side's shoulder is above the other in the side camera's image, as an angle of the
# shoulder line: asin(drop / (SHOULDER_DROP_RATIO * torso)), torso the mean of both sides' shoulder-hip lengths in the
# frame. Fitted on the recorded dumbbell rows (1164 frames with both shoulders triangulated): the 2D drop against
# the sine of the 3D shoulder line's angle to the horizontal gave 0.74 (correlation 0.98; the 2D roll within 1.8 deg
# of the 3D one, median, 3.4 at the 90th percentile). More than the 3D shoulder width over torso length (0.64): the 2D
# torso is foreshortened. It depends on the lifter's build and the camera.
SHOULDER_DROP_RATIO = 0.74
# arm_angle: the working arm from straight up, 0-180 degrees (90: the hand level with the shoulder), from how far the
# wrist is above or below the shoulder over the arm's length. Its length is this percentile of the 2D shoulder-wrist
# distance over the rep's frames (they start 3 s before t_start, the arms up and in the image plane): an arm swinging
# toward or away from the camera shortens in the image, but its height does not.
ARM_LENGTH_PERCENTILE = 95.0


@dataclass(frozen=True)
class RepFrames:
    """What a rep is measured on: side-camera frames around it and the times of its moments.

    The frames must span from at least WINDOW_FRAMES frames before the earliest moment used to WINDOW_FRAMES frames
    after the latest (for rest_peak, past t_end), and FLOOR_SECONDS before t_start for the bar moments; the live
    counter passes its buffer from MEASURE_LEAD_SECONDS (3 s) before t_start to now.
    """

    t: np.ndarray  # (T,) frame times, ascending
    kps: np.ndarray  # (T, 26, 3) 2D keypoints [x, y, conf], image y down; all-NaN rows: nobody in view
    side: str | None  # the working side, "left" or "right"; None: unknown
    # the counter's moments (start, far, end, rest_peak, leave_far) -> time, None when not known; and prev_end: the
    # t_end of the previous cycle in the set, counted or rejected (not a word of the YAML: it bounds the floor). The
    # bar moments are found in the keypoints (moment()) unless given here.
    moments: dict[str, float | None]
    min_conf: float = 0.3


def quantity(frames: RepFrames, name: str) -> np.ndarray:
    """The quantity per frame; NaN where it is not seen. Angles are in degrees; wrist_height is the counting signal's
    (the wrist above the shoulder, in torso lengths)."""
    kps = frames.kps
    if name == "torso_tilt":
        return torso_tilt(kps, frames.min_conf)
    if name == "shoulder_roll":
        return _shoulder_roll(frames)
    if name == "arm_angle":
        return _arm_angle(frames)
    if frames.side not in SIDES:
        return np.full(len(kps), np.nan)
    if name in ANGLE_SIGNALS or name == "wrist_height":
        return side_signal(kps, name, frames.side, frames.min_conf)
    raise ValueError(f"unknown quantity {name!r}")


def _shoulder_roll(frames: RepFrames) -> np.ndarray:
    """The shoulder line's roll per frame in degrees, the working side up positive (shoulder_roll above); NaN where a
    shoulder or hip is unseen, or the working side is unknown."""
    if frames.side not in SIDES:
        return np.full(len(frames.kps), np.nan)
    other = SIDES[1 - SIDES.index(frames.side)]
    joints = [frames.kps[:, KP[f"{s}_{j}"]] for s in (frames.side, other) for j in ("shoulder", "hip")]
    work_sh, work_hip, other_sh, other_hip = joints
    with np.errstate(invalid="ignore", divide="ignore"):
        seen = np.all([j[:, 2] >= frames.min_conf for j in joints], axis=0)  # NaN compares False
        torso = (
            np.linalg.norm(work_sh[:, :2] - work_hip[:, :2], axis=1)
            + np.linalg.norm(other_sh[:, :2] - other_hip[:, :2], axis=1)
        ) / 2
        ratio = (other_sh[:, 1] - work_sh[:, 1]) / (SHOULDER_DROP_RATIO * torso)  # image y points down
        roll = np.degrees(np.arcsin(np.clip(ratio, -1.0, 1.0)))
        return np.where(seen & (torso > 0), roll, np.nan)


def _arm_angle(frames: RepFrames) -> np.ndarray:
    """The working arm's angle from straight up per frame, degrees (arm_angle above); NaN where the shoulder or wrist
    is unseen, and on every frame when the working side is unknown or no arm length can be taken."""
    nothing = np.full(len(frames.kps), np.nan)
    if frames.side not in SIDES:
        return nothing
    sh, wr = frames.kps[:, KP[f"{frames.side}_shoulder"]], frames.kps[:, KP[f"{frames.side}_wrist"]]
    with np.errstate(invalid="ignore", divide="ignore"):
        seen = (sh[:, 2] >= frames.min_conf) & (wr[:, 2] >= frames.min_conf)  # NaN compares False
        lengths = np.linalg.norm(wr[:, :2] - sh[:, :2], axis=1)
        usable = seen & (lengths > 0)
        if not usable.any():
            return nothing
        arm = np.percentile(lengths[usable], ARM_LENGTH_PERCENTILE)
        rise = (sh[:, 1] - wr[:, 1]) / arm  # image y points down
        angle = 90.0 - np.degrees(np.arcsin(np.clip(rise, -1.0, 1.0)))
        return np.where(seen, angle, np.nan)


def _height(frames: RepFrames, joint: str) -> np.ndarray:
    """A joint of the working side per frame as -y in torso lengths (the median shoulder-hip distance over the frames
    where both are seen, so one foreshortened frame does not swing it); NaN where it is not seen or there is no torso
    length. It depends on where the lifter stands, so it is only compared within a rep (the bar moments)."""
    kps = frames.kps
    if frames.side not in SIDES:
        return np.full(len(kps), np.nan)
    shoulder, hip = kps[:, KP[f"{frames.side}_shoulder"]], kps[:, KP[f"{frames.side}_hip"]]
    with np.errstate(invalid="ignore"):
        seen = (shoulder[:, 2] >= frames.min_conf) & (hip[:, 2] >= frames.min_conf)
        lengths = np.linalg.norm(shoulder[:, :2] - hip[:, :2], axis=1)[seen]
        lengths = lengths[lengths > 0]
        if not len(lengths):
            return np.full(len(kps), np.nan)
        point = kps[:, KP[f"{frames.side}_{joint}"]]
        return np.where(point[:, 2] >= frames.min_conf, -point[:, 1] / np.median(lengths), np.nan)


def moment(frames: RepFrames, name: str) -> float | None:
    """A moment's time: as given in frames.moments, or found in the keypoints for a bar moment; None when unknown."""
    if name in frames.moments or name not in DERIVED_MOMENTS:
        return frames.moments.get(name)
    return {"bar_off_floor": _bar_off_floor, "bar_at_knee": _bar_at_knee, "bar_on_floor": _bar_on_floor}[name](frames)


def _floor(frames: RepFrames, wrist: np.ndarray) -> tuple[float, np.ndarray] | None:
    """The floor level of the smoothed wrist height `wrist` and the frames it is taken from: within FLOOR_SECONDS
    before t_start and from PREV_DESCENT_SECONDS after the previous pull's t_end, its FLOOR_PERCENTILE; None with fewer
    than FLOOR_MIN_FRAMES seen there."""
    start, prev_end = moment(frames, "start"), frames.moments.get("prev_end")
    if start is None:
        return None
    first = start - FLOOR_SECONDS if prev_end is None else max(start - FLOOR_SECONDS, prev_end + PREV_DESCENT_SECONDS)
    window = (frames.t >= first) & (frames.t <= start) & ~np.isnan(wrist)
    if window.sum() < FLOOR_MIN_FRAMES:
        return None
    return float(np.percentile(wrist[window], FLOOR_PERCENTILE)), window


def _bar_off_floor(frames: RepFrames) -> float | None:
    """The last frame of the floor window (_floor) where the wrist was still at the floor (within BAR_OFF_MARGIN
    torso lengths above it): when the bar left the floor."""
    wrist = _smooth(_height(frames, "wrist"))
    found = _floor(frames, wrist)
    if found is None:
        return None
    floor, window = found
    on_floor = np.flatnonzero(window & (wrist <= floor + BAR_OFF_MARGIN))
    return float(frames.t[on_floor[-1]])


def _bar_on_floor(frames: RepFrames) -> float | None:
    """The first frame after t_end where the wrist was back at the floor (_floor, within BAR_OFF_MARGIN): when the
    bar landed. None if it has not been seen there (yet: the live counter asks again on later frames)."""
    wrist = _smooth(_height(frames, "wrist"))
    found, end = _floor(frames, wrist), moment(frames, "end")
    if found is None or end is None:
        return None
    with np.errstate(invalid="ignore"):
        landed = np.flatnonzero((frames.t > end) & (wrist <= found[0] + BAR_OFF_MARGIN))  # NaN compares False
    return float(frames.t[landed[0]]) if len(landed) else None


def _bar_at_knee(frames: RepFrames) -> float | None:
    """The first frame after the bar left the floor, up to t_far, where the wrist was at or above the same side's knee
    in that frame."""
    off, far = moment(frames, "bar_off_floor"), moment(frames, "far")
    if off is None or far is None:
        return None
    wrist, knee = _height(frames, "wrist"), _height(frames, "knee")
    with np.errstate(invalid="ignore"):
        reached = (frames.t > off) & (frames.t <= far) & (wrist >= knee)  # NaN compares False
    hits = np.flatnonzero(reached)
    return float(frames.t[hits[0]]) if len(hits) else None


def _smooth(values: np.ndarray) -> np.ndarray:
    """A rolling median of the valid values within SMOOTH_FRAMES either side; NaN stays NaN."""
    out = np.full(len(values), np.nan)
    for i in np.flatnonzero(~np.isnan(values)):
        window = values[max(0, i - SMOOTH_FRAMES) : i + SMOOTH_FRAMES + 1]
        out[i] = np.median(window[~np.isnan(window)])
    return out


def _nearest(frames: RepFrames, name: str) -> int | None:
    """The index of the frame nearest a moment; None when the moment is unknown or no frame is close to it."""
    t = moment(frames, name)
    if t is None or len(frames.t) < 2:
        return None
    gaps = np.abs(frames.t - t)
    i = int(gaps.argmin())
    return None if gaps[i] > 1.5 * float(np.median(np.diff(frames.t))) else i


def _at(frames: RepFrames, values: np.ndarray, name: str) -> float | None:
    """The values around a moment, as one number: their median, which one noisy frame cannot move."""
    i = _nearest(frames, name)
    if i is None:
        return None
    window = values[max(0, i - WINDOW_FRAMES) : i + WINDOW_FRAMES + 1]
    window = window[~np.isnan(window)]
    return float(np.median(window)) if len(window) else None


def _span(frames: RepFrames, span: tuple[str, str]) -> tuple[float, float] | None:
    """The times a span runs between; None when one of its moments is unknown or it is empty."""
    a, b = (moment(frames, m) for m in span)
    return (a, b) if a is not None and b is not None and a < b else None


def measure(frames: RepFrames, m: Measure) -> float | None:
    """One measure's value on the rep's frames, unrounded; None when it cannot be measured."""
    if m.kind in ("time_s", "change"):
        a, b = (moment(frames, x) for x in m.moments)
        if a is None or b is None or a == b:  # the same moment: a rep counted from the far end never showed its start
            return None
        if m.kind == "time_s":
            return b - a if b > a else None
        values = quantity(frames, m.of[0])
        first, second = _at(frames, values, m.moments[0]), _at(frames, values, m.moments[1])
        return None if first is None or second is None else first - second
    if m.kind == "at":
        return _at(frames, quantity(frames, m.of[0]), m.moments[0])
    if m.kind != "over":
        raise ValueError(f"unknown measure kind {m.kind!r}")
    span = _span(frames, m.span)
    if span is None:
        return None
    raw = quantity(frames, m.of[0])
    inside = (frames.t >= span[0]) & (frames.t <= span[1])
    values = _smooth(raw)[inside]
    values = values[~np.isnan(values)]
    if not len(values):
        return None
    if m.take == "gain":  # how far it went above where it started
        first = _at(frames, raw, m.span[0])
        return None if first is None else float(np.max(values)) - first
    return float(TAKE[m.take](values))


def measure_checks(frames: RepFrames, checks: tuple[CheckDef, ...]) -> dict[str, float | None]:
    """Each check's value, rounded to its digits; None when it could not be measured."""
    out = {}
    for check in checks:
        value = measure(frames, check.measure)
        out[check.key] = None if value is None or not math.isfinite(value) else round(value, check.digits)
    return out
