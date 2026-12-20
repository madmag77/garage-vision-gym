"""The lab report for a new exercise: how each candidate signal moves in a recording, so the counter's thresholds in
exercises.yaml can be chosen from real reps (vision/README.md, "Adding a new exercise").

The analysis is pure (keypoints in, a report out) so it is tested without a GPU; `gymvision lab-report` runs pose on a
`gymvision record` recording (lab_keypoints) and prints format_report."""

from __future__ import annotations

import sys
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path

import numpy as np

from gymvision.filters import smooth_signal
from gymvision.keypoints import N_KEYPOINTS, KeypointSequence
from gymvision.signals import SIDES, SIGNALS, side_signal, torso_tilt

TILT = "torso_tilt"  # reported for min_torso_tilt and form checks; not a counter signal (exercises.yaml)
# What a signal's full movement spans, to compare signals in different units: angles in degrees, wrist height in
# torso lengths (wrist at the hip to wrist an arm's length overhead), torso tilt in degrees from vertical.
SCALE = {"knee_angle": 180.0, "hip_angle": 180.0, "elbow_angle": 180.0, "wrist_height": 2.5, TILT: 90.0}
# A swing smaller than this is noise, not a turning point, whatever the signal's range.
MIN_SWING = {"knee_angle": 15.0, "hip_angle": 15.0, "elbow_angle": 15.0, "wrist_height": 0.2, TILT: 10.0}
SWING_FRACTION = 0.4  # a turning point needs a swing of this much of the signal's p5-p95 range (or MIN_SWING)
MIN_COVERAGE = 0.5  # a signal valid in fewer frames than this is not suggested
REST_PERCENTILE = 20  # the rest end: this percentile of the returns to rest, from the least complete one
FAR_PERCENTILE = 80  # the far end: this percentile of the far ends, from the deepest one
REST_MARGIN = 0.15  # rest_threshold: this fraction of the amplitude short of the least complete return to rest
ROM_MARGIN = 0.10  # full_rom_threshold: this fraction of the amplitude back from the shallowest far end
DIGITS = {"wrist_height": 2}  # decimals in the suggested thresholds; angles get whole degrees


@dataclass(frozen=True)
class Turn:
    kind: str  # "peak" | "valley"
    t: float
    value: float


@dataclass(frozen=True)
class SignalReport:
    signal: str
    side: str  # "left" | "right" | "both" (torso tilt)
    coverage: float  # fraction of frames with a value
    lo: float  # min, p5, p95, max of the smoothed signal (NaN without values)
    p5: float
    p95: float
    hi: float
    turns: tuple[Turn, ...]
    median: float = float("nan")  # of the smoothed signal: nearer the end where the lifter waits (rest)

    def values(self, kind: str) -> list[float]:
        return [turn.value for turn in self.turns if turn.kind == kind]

    @property
    def amplitude(self) -> float:
        """Median peak minus median valley; NaN without both."""
        peaks, valleys = self.values("peak"), self.values("valley")
        return float(np.median(peaks) - np.median(valleys)) if peaks and valleys else float("nan")

    @property
    def cycles(self) -> int:
        """Full swings there and back: two turns after the first."""
        return max(len(self.turns) - 1, 0) // 2


@dataclass(frozen=True)
class Suggestion:
    signal: str
    side: str
    rest_side: str
    rest_threshold: float
    far_threshold: float
    full_rom_threshold: float
    cycles: int = 0  # the signal's cycles in the recording
    shallow: int = 0  # far ends short of full_rom_threshold: reps these thresholds would call partial
    unrested: int = 0  # returns short of rest_threshold: reps these thresholds would not end

    def yaml(self) -> str:
        return (
            f"signal: {self.signal}\n"
            f"counter: {{rest_side: {self.rest_side}, rest_threshold: {_num(self.rest_threshold)}, "
            f"far_threshold: {_num(self.far_threshold)}, full_rom_threshold: {_num(self.full_rom_threshold)}}}"
        )


def turning_points(t: np.ndarray, x: np.ndarray, min_swing: float) -> list[Turn]:
    """The signal's alternating peaks and valleys: an extreme counts once the signal has moved `min_swing` back from
    it (a zigzag with hysteresis), so jitter smaller than that never makes a turn. NaN samples are skipped. The last
    extreme counts too when the signal got min_swing away from the turn before it (a rep's return to rest that the
    recording ends on)."""
    t, x = np.asarray(t, dtype=float), np.asarray(x, dtype=float)
    idx = np.flatnonzero(np.isfinite(x))
    if len(idx) == 0 or not min_swing > 0:
        return []
    turns: list[Turn] = []
    hi = lo = int(idx[0])
    direction = 0  # +1 rising (tracking a peak), -1 falling (tracking a valley), 0 not yet moved min_swing
    for i in idx[1:]:
        v = x[i]
        if direction == 0:
            hi = i if v > x[hi] else hi
            lo = i if v < x[lo] else lo
            if x[hi] - x[lo] >= min_swing:
                if hi > lo:  # rose last: the valley before it is the first turn
                    turns.append(Turn("valley", float(t[lo]), float(x[lo])))
                    direction = 1
                else:
                    turns.append(Turn("peak", float(t[hi]), float(x[hi])))
                    direction = -1
        elif direction == 1:
            if v > x[hi]:
                hi = i
            elif x[hi] - v >= min_swing:
                turns.append(Turn("peak", float(t[hi]), float(x[hi])))
                direction, lo = -1, i
        else:
            if v < x[lo]:
                lo = i
            elif v - x[lo] >= min_swing:
                turns.append(Turn("valley", float(t[lo]), float(x[lo])))
                direction, hi = 1, i
    if direction == 1:
        turns.append(Turn("peak", float(t[hi]), float(x[hi])))
    elif direction == -1:
        turns.append(Turn("valley", float(t[lo]), float(x[lo])))
    return turns


def analyze_signal(
    t: np.ndarray, x: np.ndarray, signal: str, side: str, smoothing: tuple[float, float] | None = (1.5, 0.01)
) -> SignalReport:
    """One signal's range and turning points over time. `smoothing` is the One-Euro (min_cutoff, beta) the counter
    applies (exercises.yaml defaults), so the values match what the thresholds are compared with; None: raw."""
    t, x = np.asarray(t, dtype=float), np.asarray(x, dtype=float)
    if smoothing is not None and len(t):
        x = smooth_signal(t, x, *smoothing)
    good = x[np.isfinite(x)]
    coverage = len(good) / len(x) if len(x) else 0.0
    if len(good) == 0:
        nan = float("nan")
        return SignalReport(signal, side, coverage, nan, nan, nan, nan, ())
    lo, p5, p95, hi = (float(v) for v in np.percentile(good, [0, 5, 95, 100]))
    swing = max(MIN_SWING[signal], SWING_FRACTION * (p95 - p5))
    turns = tuple(turning_points(t, x, swing))
    return SignalReport(signal, side, coverage, lo, p5, p95, hi, turns, float(np.median(good)))


def analyze_keypoints(seq: KeypointSequence, min_conf: float = 0.3) -> list[SignalReport]:
    """Every counter signal for each body side, then the torso tilt (both sides together), from 2D keypoints."""
    reports = [
        analyze_signal(seq.t, side_signal(seq.kps, name, side, min_conf), name, side)
        for name in SIGNALS
        for side in SIDES
    ]
    reports.append(analyze_signal(seq.t, torso_tilt(seq.kps, min_conf), TILT, "both"))
    return reports


def suggestions(reports: list[SignalReport], n: int = 3) -> list[Suggestion]:
    """Up to `n` counter signals with first-guess thresholds, the one whose rest and far ends separate most first
    (against the signal's SCALE). A candidate needs at least two peaks and two valleys in at least MIN_COVERAGE of
    the frames.

    rest_side: the end the signal spends more time at (its median is on that side of the half-way point between the
    median peak and the median valley): the lifter waits at rest between reps, while a recording may start or end
    mid-movement (a bench clip starting at the unrack). Each end is
    taken robustly, so one odd cycle (unracking, stepping out) does not spoil it: the rest end at the REST_PERCENTILE
    least complete return, the far end at the FAR_PERCENTILE shallowest. rest_threshold sits REST_MARGIN of the
    amplitude short of that rest end, full_rom_threshold ROM_MARGIN back from that far end, far_threshold half-way
    between them. A signal whose ends overlap gets no suggestion. Each suggestion says how many recorded cycles its
    thresholds would miss (shallow, or not back to rest): check those against the turning points."""
    out: list[tuple[float, Suggestion]] = []
    for r in reports:
        if r.signal not in SIGNALS or r.coverage < MIN_COVERAGE:
            continue
        if len(r.values("peak")) < 2 or len(r.values("valley")) < 2:
            continue
        half_way = (np.median(r.values("peak")) + np.median(r.values("valley"))) / 2
        rest_side = "high" if r.median >= half_way else "low"
        sign = 1.0 if rest_side == "high" else -1.0
        rest = np.array(r.values("peak" if rest_side == "high" else "valley"))
        far = np.array(r.values("valley" if rest_side == "high" else "peak"))
        rest_end = float(np.percentile(rest, REST_PERCENTILE if rest_side == "high" else 100 - REST_PERCENTILE))
        far_end = float(np.percentile(far, FAR_PERCENTILE if rest_side == "high" else 100 - FAR_PERCENTILE))
        amp = sign * (rest_end - far_end)
        if not amp > 0:
            continue
        digits = DIGITS.get(r.signal, 0)
        rest_threshold = round(rest_end - sign * REST_MARGIN * amp, digits)
        full_rom = round(far_end + sign * ROM_MARGIN * amp, digits)
        far_threshold = round((rest_threshold + full_rom) / 2, digits)
        if not sign * rest_threshold > sign * far_threshold >= sign * full_rom:
            continue  # rounding closed the gap
        shallow = int((sign * far > sign * full_rom).sum())
        unrested = int((sign * rest < sign * rest_threshold).sum())
        found = Suggestion(r.signal, r.side, rest_side, rest_threshold, far_threshold, full_rom, r.cycles)
        out.append((amp / SCALE[r.signal], replace(found, shallow=shallow, unrested=unrested)))
    out.sort(key=lambda pair: -pair[0])
    return [s for _, s in out[:n]]


def suggest(reports: list[SignalReport]) -> Suggestion | None:
    """The first of suggestions(), or None."""
    found = suggestions(reports, 1)
    return found[0] if found else None


def _num(v: float) -> str:
    return f"{v:g}" if abs(v) >= 10 else f"{v:.2f}"


def _fmt(v: float) -> str:
    return "-" if np.isnan(v) else _num(v) if abs(v) < 10 else f"{v:.0f}"


def _spread(values: list[float]) -> str:
    if not values:
        return "-"
    return f"{len(values)} x {_fmt(float(np.median(values)))} ({_fmt(min(values))}..{_fmt(max(values))})"


def format_report(camera: str, reports: list[SignalReport], found: list[Suggestion] | Suggestion | None) -> str:
    """The table of every signal, then the suggestions (suggestions(); the first is the best), with the best one's
    turning points; the exercises.yaml lines only for the side camera, whose view the counter uses (or 3D)."""
    if isinstance(found, Suggestion):
        found = [found]
    found = list(found or [])
    lines = [
        f"== {camera} camera ==",
        f"{'signal':14s} {'side':5s} {'seen':>5s} {'min':>6s} {'p5':>6s} {'p95':>6s} {'max':>6s} {'cycles':>6s}  "
        "peaks: n x median (min..max)   valleys",
    ]
    for r in reports:
        lines.append(
            f"{r.signal:14s} {r.side:5s} {r.coverage:5.0%} {_fmt(r.lo):>6s} {_fmt(r.p5):>6s} {_fmt(r.p95):>6s} "
            f"{_fmt(r.hi):>6s} {r.cycles:6d}  {_spread(r.values('peak')):28s} {_spread(r.values('valley'))}"
        )
    if not found:
        lines.append("no counter signal moves in at least two clear cycles here")
        return "\n".join(lines)
    best = found[0]
    report = next(r for r in reports if (r.signal, r.side) == (best.signal, best.side))
    lines.append(f"moves most: {best.signal} ({best.side} side); its turning points (s from the start):")
    lines += [f"  {turn.t:7.2f}  {turn.kind:6s} {_fmt(turn.value)}" for turn in report.turns]
    if camera != "side":  # exercises.yaml's thresholds are for the side view (or 3D)
        return "\n".join(lines)
    lines.append("first guesses for exercises.yaml, best first (check them against the turning points; a rep counts")
    lines.append("once per cycle, so pick the signal whose cycle count matches the reps you did):")
    for i, s in enumerate(found, 1):
        misses = f"{s.shallow} shallow, {s.unrested} not back to rest"
        lines.append(f"  {i}. {s.signal} ({s.side} side): {s.cycles} cycles, {misses}")
        lines += ["     " + line for line in s.yaml().splitlines()]
    return "\n".join(lines)


def lab_keypoints(
    directory: Path,
    camera: str,
    estimator,
    spot: tuple[float, float],
    t0: float,
    progress: Callable[[str], None] = lambda msg: print(msg, file=sys.stderr, flush=True),
) -> KeypointSequence:
    """Pose on every frame of one camera of a recording, the lifter picked as live does (MainPersonTracker from
    `spot`); times in seconds from t0 (the recording's first frame, so the cameras share one clock)."""
    from gymvision.live.record import iter_recording
    from gymvision.live.tracking import MainPersonTracker

    tracker = MainPersonTracker(spot=spot)
    times, rows = [], []
    width = height = 0
    for i, frame in enumerate(iter_recording(directory, camera)):
        height, width = frame.image.shape[:2]
        keypoints, scores = estimator(frame.image)
        person = tracker.select(frame.t, keypoints, scores, width, height)
        times.append(frame.t - t0)
        rows.append(person if person is not None else np.full((N_KEYPOINTS, 3), np.nan))
        if (i + 1) % 300 == 0:
            progress(f"lab-report: {camera}: {i + 1} frames")
    if not times:
        raise ValueError(f"{directory}: the {camera} recording has no frames")
    return KeypointSequence(t=np.array(times), kps=np.stack(rows), width=width, height=height, source=camera)
