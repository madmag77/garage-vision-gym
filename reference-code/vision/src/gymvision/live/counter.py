"""Causal rep counting for a live stream (M2).

count_reps (pipeline.py) counts a finished recording. LiveCounter takes one frame at a time and reports what each
frame completed as events, so it can run on a camera stream that lasts a whole workout:

- the body side is chosen causally (SideSelector) instead of from the whole recording;
- bar drift is checked per rep when the rep completes, from a rolling buffer of the side camera's keypoints (frames
  with nobody in them included, so the visibility rule sees the same frames count_reps does);
- each frame's value may come from the 3D fusion or the 2D side view (`sources`); thresholds are the same;
- a rep of an exercise with min_torso_tilt (dumbbell rows: done bent over) whose median torso tilt from vertical, from
  the side camera's keypoints, was smaller is rejected as "posture": arm movements while standing (picking up, putting
  down, switching dumbbells) are not reps. A rep with no visible torso is kept;
- a rep of an exercise with min_top_elbow_angle (the overhead press) is rejected as "posture" too when neither elbow
  was at least that straight just before the rep's end (pipeline.arm_rejection): someone walking up to the camera,
  whose keypoints put a wrist above the shoulder with the elbow folded shut. A rep with no visible elbow is kept;
- each counted rep carries `metrics`: the exercise's form checks (exercises.yaml `checks`, measures.py) measured
  on the side camera's buffered keypoints, keyed by check name. A check at a moment after the rep's end
  (checks.LATE_MOMENTS: a press's lockout, a deadlift's landing) holds the rep's event until that moment is known (at
  most LATE_TIMEOUTS); the counts, rejections and set timing are not delayed;
- a 2D rep whose moving joint (the signal's vertex) was outside the side camera's image is rejected: the pose model
  still places joints it cannot see (a lifter walking out of the frame), and a rep built from them was not seen;
- a rep whose torso (the side camera's confident shoulders and hips, median over the rep's frames) was within
  frame_edge_margin of the image's left or right edge is rejected as "frame_edge": the lifter works in the middle of
  the frame, and someone at its edge (walking past, loading plates, racking a bar) is not lifting. A rep with no
  confident torso is kept;
- a rep whose torso (the side camera's confident shoulder-hip lengths, median over the rep's frames) was longer than
  max_torso_size of the image height is rejected as "too_close": someone right in front of the side camera, whose
  half-seen body the pose model still fits a skeleton to. A rep with no confident torso is kept;
- a rep of an exercise with min_wrist_height (the squat: the hands hold the bar on the back) is rejected as "posture"
  when the higher hand, median over the rep's frames, was lower than that (picking a plate up off the floor). A rep
  with no visible wrist is kept;
- the counter resets to its initial state when a set is over (8 s without a rep, or the exercise's set_gap_seconds,
  which falls back to 8 s once a set's lifter has been out of rest longer than max_rep_seconds; nobody in view for
  3 s; or a command), so a first rep from the far end (a press from the rack) is handled in every
  set, not once per stream; after a set with reps or an absence the body side is chosen afresh (a lifter back
  facing the other way: the side now nearer).

On every golden fixture it counts what count_reps counts (tests/test_live_golden.py).
"""

from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass, field, replace

import numpy as np

from gymvision.counter import Rejected, Rep, RepCounter
from gymvision.exercises import ExerciseConfig
from gymvision.filters import OneEuroFilter
from gymvision.keypoints import KP, N_KEYPOINTS, KeypointSequence
from gymvision.measures import RepFrames, measure_checks, moment
from gymvision.pipeline import TOP_SECONDS, arm_rejection, bar_drift, hands_rejection, posture_rejection
from gymvision.signals import ANGLE_SIGNALS, SIDES, SideSelector, side_values

SideValues = dict[str, tuple[float, float]]  # side -> (value, conf); conf is -1 where the value is undefined
NOBODY = np.full((N_KEYPOINTS, 3), np.nan)
HISTORY_FRAMES = 600  # per lane, for the mirror check: 20 s at 30 fps, longer than any rep
# A rep of an exercise with a check at a late moment (checks.LATE_MOMENTS, after the rep is counted) is sent when
# every late moment it needs is known, and at the latest this long after its t_end, per moment (LATE_TIMEOUTS).
# rest_peak: on the recorded presses the events went out 0.50-1.00 s after t_end (median 0.64), 2 of 23 at this cap.
HOLD_SECONDS = 1.0
# bar_on_floor: a deadlift's t_end is the hips passing 115 deg on the way down, with the bar still about knee high; on
# the recorded pulls it landed 0.66-1.37 s later (median 0.8), about 0.6 of the way through a lowering timed from
# leave_far. 3 s still times a lowering of about 5 s: a slow lowering is what the check coaches. (Per-set clips start
# 5 s before the first rep, asked for when core gets its event: a rep of up to 8 s plus this hold is 16 s back, inside
# the 20 s the clipper keeps.)
LANDING_SECONDS = 3.0
LATE_TIMEOUTS = {"rest_peak": HOLD_SECONDS, "bar_on_floor": LANDING_SECONDS}
# Frames reach the counter up to about 0.3 s after their capture time (pose p95 <= 100 ms, the pairing wait 0.16 s).
# tick() times a held rep out on the wall clock, which capture times are on, only this much later, so it stands in
# for frames that stopped coming (a stalled camera) and never cuts short the frames still on their way.
FRAME_DELAY_SECONDS = 0.5
# The peak has passed once the two newest samples since it are each at least this fraction of the rest-far band back
# from it (a press: 0.0175 torso lengths). Less, and a plateau's jitter passed it as soon as the plateau was reached,
# before the elbows had locked out.
PEAK_DROP_FRACTION = 0.05
# A rep's checks are measured on the side camera's frames from this long before its t_start: bar_off_floor looks for
# the floor over the 3 s before t_start (measures.FLOOR_SECONDS).
MEASURE_LEAD_SECONDS = 3.0
# leave_far: the last frame before t_end whose smoothed signal is within this fraction of the rest-far band of the
# rep's far extreme (a deadlift leaving lockout)
LEAVE_FAR_FRACTION = 0.1


@dataclass(frozen=True)
class LiveConfig:
    side_switch_seconds: float = 1.0  # SideSelector: how long the other side must be better before switching
    side_margin: float = 0.1  # SideSelector: how much more confident counts as better
    drift_buffer_seconds: float = 30.0  # side-camera keypoints kept for bar drift; longer than any rep
    set_gap_seconds: float = 8.0  # spec §4: a set ends after 8 s with no rep
    absent_seconds: float = 3.0  # nobody in view this long ends the set
    switch_gap_seconds: float = 30.0  # sides: each, one arm done: time allowed to switch arms before the set ends
    activity_seconds: float = 1.5  # sides: each: window of the arm movement measure (mirror check)
    # sides: each: a rep is a mirror when the other arm's signal correlates this much (an overlapping counted rep, or
    # the more active arm): mirrors 2-6 frames apart measure >= 0.66, alternating curls <= -0.16
    mirror_corr: float = 0.6
    # sides: both: which arm moved more is judged from this long before a cycle to its end (see _is_mirror)
    span_lead_seconds: float = 2.0
    min_seen_fraction: float = 0.5  # sides: both: the other arm can own a press only if seen in this much of it
    # A 2D rep is rejected when the signal's vertex joint was outside the image in more than this fraction of its
    # frames. The phantom row rep (dumbbell_row-01 walk-off) had its elbow outside in 68% of them; real reps 0%. (That
    # rep is now rejected as posture first, its median torso tilt being 2 degrees; the rule still guards other lifts.)
    outside_image_fraction: float = 0.25
    # A rep is rejected when the median torso position over its frames was within this fraction of the image width of
    # its left or right edge. On the recorded workout (deadlift, overhead press) the torso of every real rep was at
    # 47-63% of the side camera's width, and of every phantom (walking past, racking, loading) at 1-6% or 98-100%.
    frame_edge_margin: float = 0.15
    # A rep is rejected when the torso (the side camera's confident shoulder-hip lengths, their mean per frame, median
    # over the rep's frames) was longer than this fraction of the image height: someone right at the camera, not a
    # lifter at the rack. Real reps of seven exercises measured 0.19-0.25; once a
    # lifter standing in front of the side camera, counted a squat from a half-seen body, 0.47-0.58.
    # A fraction of the HEIGHT: the side camera is landscape. Turned to portrait, the same close-up would
    # read about half as much and this would need measuring again.
    max_torso_size: float = 0.35


@dataclass(frozen=True)
class RepCounted:
    """A rep the counter accepted, full or partial."""

    t: float  # rep.t_end: capture time of the frame that completed the rep
    set_index: int  # 1-based; a reset after a set with reps starts the next one
    count: int  # full reps in this set so far; a partial rep leaves it unchanged
    partial_count: int
    rep: Rep
    side: str  # body side whose signal completed the rep
    source: str  # "3d" or "2d": where that side's value came from on the completing frame
    count_by_side: dict[str, int] | None = None  # sides: each: full reps per arm in this set
    # the exercise's form checks by check name (exercises.yaml `checks`, measures.py), each rounded to the check's
    # digits; None where it could not be measured; {} for an exercise without checks
    metrics: dict[str, float | None] = field(default_factory=dict)


@dataclass(frozen=True)
class RepRejected:
    t: float  # when the cycle ended
    set_index: int
    t_start: float
    reason: str  # for people: what went wrong, with numbers
    side: str
    code: str  # stable, for programs: one of REJECT_CODES


@dataclass(frozen=True)
class SetIdle:
    """The counter reset after a set with reps; core decides what it means for its own set state (spec §5)."""

    t: float
    set_index: int  # the set that ended
    reason: str  # "no_rep" | "person_absent" | "command"
    count: int
    partial_count: int
    count_by_side: dict[str, int] | None = None  # sides: each: full reps per arm in this set


CounterEvent = RepCounted | RepRejected | SetIdle


class _Lane:
    """One signal stream: One-Euro smoothing, a RepCounter, and when the counter last changed phase."""

    def __init__(self, exercise: ExerciseConfig) -> None:
        self.filter = OneEuroFilter(exercise.smoothing.min_cutoff, exercise.smoothing.beta)
        self.counter = RepCounter(exercise.counter)
        self.phase = self.counter.phase
        self.phase_since: float | None = None
        self._n_rejected = 0
        self._recent: deque[tuple[float, float, float]] = deque()  # (t, smoothed, conf) over the activity window
        self.history: deque[tuple[float, float]] = deque(maxlen=HISTORY_FRAMES)  # (t, smoothed) for the mirror check
        self.counted: deque[tuple[float, float]] = deque(maxlen=4)  # (t_start, t_end) of its latest counted reps
        # (a few: only one can overlap a new rep on the other lane)
        # t_end of its latest finished cycle in this set, counted or not (prev_end for the checks): a rejected pull's
        # lowering is no more the floor than a counted one's
        self.last_end: float | None = None

    def update(self, t: float, value: float, conf: float = 1.0, tau: float = 1.5) -> tuple[Rep | None, list[Rejected]]:
        smoothed = self.filter(t, value)
        rep = self.counter.update(t, smoothed)
        if self.phase_since is None or self.counter.phase != self.phase:
            self.phase, self.phase_since = self.counter.phase, t
        self._recent.append((t, smoothed, conf if not math.isnan(smoothed) else 0.0))
        while self._recent[0][0] < t - tau:
            self._recent.popleft()
        self.history.append((t, smoothed))
        rejected = self.counter.rejected[self._n_rejected :]
        self._n_rejected += len(rejected)
        return rep, rejected

    @property
    def activity(self) -> float:
        """How much the arm moved lately: the robust range (10th to 90th percentile) of the smoothed signal over the
        last `tau` seconds, times its mean confidence there (0 on frames without a value).

        A range, not the summed |change|: pose jitter (the hidden far arm's guess, 10 px) adds |change| every frame
        and made a jittery, less confident mirror look like the arm that moved more, while it barely widens a range
        whose ends are percentiles. The working arm and its mirror trace the same movement, so the more confident
        one, the working arm, scores higher. Frames without a value add no range and lower the mean confidence, so
        a jump across a gap is no spike."""
        values = [v for _, v, _ in self._recent if not math.isnan(v)]
        if len(values) < 2:
            return 0.0
        lo, hi = np.percentile(values, [10.0, 90.0])
        return float(hi - lo) * float(np.mean([c for _, _, c in self._recent]))

    def window(self, t0: float, t1: float) -> dict[float, float]:
        """Smoothed values from t0 to t1, by frame time."""
        return {t: v for t, v in self.history if t0 <= t <= t1}

    def settled(self, t: float, seconds: float) -> bool:
        """At rest (or not started), or stuck in one phase for `seconds`: resetting loses no rep in progress."""
        return self.phase in ("unknown", "rest") or (self.phase_since is not None and t - self.phase_since >= seconds)


def vertex_joint(signal: str) -> str:
    """The joint whose movement makes the signal: the angle's vertex, or the wrist for wrist_height."""
    return ANGLE_SIGNALS[signal][1] if signal in ANGLE_SIGNALS else "wrist"


class LiveCounter:
    """Counts one exercise from a live stream of frames; update() returns the events each frame completed."""

    def __init__(
        self, exercise: ExerciseConfig, config: LiveConfig = LiveConfig(), frame_size: tuple[int, int] | None = None
    ) -> None:
        """frame_size: (width, height) of the side camera's image; 2D reps whose signal joints left it are rejected.
        None: not checked."""
        self.exercise = exercise
        self.config = config
        self.frame_size = frame_size
        self._selector = SideSelector(exercise.min_conf, config.side_switch_seconds, config.side_margin)
        self._buffer: deque[tuple[float, np.ndarray]] = deque()
        self.set_index = 1
        self._t_activity: float | None = None  # last rep or reset; the no-rep timer runs from here
        self._t_seen: float | None = None  # last frame with someone in view
        self.ignored_mirror = 0  # sides: each and both: reps ignored as the other arm's mirror, over the whole stream
        self._late = frozenset().union(*(c.measure.late_moments for c in exercise.checks))  # what a rep waits for
        # counted, waiting for their late moments (metrics still empty), with their prev_end; in the order counted. If
        # frames stop coming (a camera lost), the coordinator's tick() sends them once their wait is over.
        self._held: list[tuple[RepCounted, float | None]] = []
        self._start_set()

    @property
    def count(self) -> int:
        return self._count

    @property
    def partial_count(self) -> int:
        return self._partial

    def _start_set(self) -> None:
        keys: tuple[str | None, ...] = SIDES if self.exercise.sides in ("each", "both") else (None,)
        self._lanes: dict[str | None, _Lane] = {key: _Lane(self.exercise) for key in keys}
        self._count = 0
        self._partial = 0
        self._dirty = False  # a rep (full or partial) was counted in this set
        self._by_side = dict.fromkeys(SIDES, 0)  # full reps per arm (sides: each)

    def update(
        self,
        t: float,
        values: SideValues,
        kps2d: np.ndarray | None = None,
        sources: dict[str, str] | None = None,
    ) -> list[CounterEvent]:
        """Feed one frame.

        values: side_values() of the frame (fused or 2D); kps2d: the side camera's (26, 3) main person, for bar drift,
        or None when nobody was found; sources: per side, "3d" or "2d" (default "2d").
        """
        self._remember(t, kps2d)
        valid = {s: values[s][1] >= self.exercise.min_conf for s in SIDES}
        if self._t_activity is None:
            self._t_activity = t
        if kps2d is not None or any(valid.values()):
            self._t_seen = t
        events: list[CounterEvent] = self._maybe_reset(t)
        outputs = []
        for key, lane in self._lanes.items():
            side, value = self._lane_input(t, key, values, valid)
            conf = values[side][1] if side is not None and valid.get(side) else 0.0
            outputs.append((lane, side, *lane.update(t, value, conf, self.config.activity_seconds)))
        for lane, side, rep, rejected in outputs:
            for r in rejected:
                lane.last_end = r.t_end
                if self.exercise.sides == "both" and self._is_mirror(r.t_start, r.t_end, side):
                    continue  # the less active arm's view of a movement the other arm is doing: not news
                events.append(RepRejected(r.t_end, self.set_index, r.t_start, r.reason, side or "", r.code))
            if rep is not None:
                events += self._on_rep(rep, side or "", (sources or {}).get(side, "2d"))
        events += self._release(t)
        return events

    def _lane_input(self, t: float, key: str | None, values: SideValues, valid: dict[str, bool]):
        """(side, value) a lane gets this frame: its own side for a per-side lane; otherwise the selector's side,
        falling back to the other side on a frame where the chosen one is not valid (as compute_signal does)."""
        if key is not None:
            return key, values[key][0] if valid[key] else math.nan
        side = self._selector.update(t, {s: values[s][1] if valid[s] else -1.0 for s in SIDES})
        if side is None:
            return None, math.nan
        other = "right" if side == "left" else "left"
        for s in (side, other):
            if valid[s]:
                return s, values[s][0]
        return side, math.nan

    def _remember(self, t: float, kps2d: np.ndarray | None) -> None:
        self._buffer.append((t, NOBODY if kps2d is None else np.asarray(kps2d, dtype=float)))
        while self._buffer[0][0] < t - self.config.drift_buffer_seconds:
            self._buffer.popleft()

    def _on_rep(self, rep: Rep, side: str, source: str) -> list[CounterEvent]:
        ex = self.exercise
        lane = self._lane_of(side)
        # whether it is counted or not (_Lane.last_end), and also for a rep ignored below as the other arm's mirror:
        # harmless, because only the floor-window checks (a deadlift's bar_off_floor) read prev_end, and no one-arm
        # exercise has one today
        prev_end, lane.last_end = lane.last_end, rep.t_end
        both = ex.sides == "both"
        if both and self._is_mirror(rep.t_start, rep.t_end, side):
            # before the rejections below: the far arm's view of a press (its wrist guessed off the image, say) is not
            # a rejected press
            self.ignored_mirror += 1
            return []
        if ex.min_torso_tilt is not None:
            frames = [kps for t, kps in self._buffer if rep.t_start <= t <= rep.t_end]  # NOBODY frames are NaN: skipped
            reason = posture_rejection(np.stack(frames), ex) if frames else None
            if reason is not None:
                return [RepRejected(rep.t_end, self.set_index, rep.t_start, reason, side, "posture")]
        if ex.min_top_elbow_angle is not None:
            frames = [kps for t, kps in self._buffer if rep.t_end - TOP_SECONDS <= t <= rep.t_end]
            reason = arm_rejection(np.stack(frames), ex) if frames else None
            if reason is not None:
                return [RepRejected(rep.t_end, self.set_index, rep.t_start, reason, side, "posture")]
        if ex.min_wrist_height is not None:
            frames = [kps for t, kps in self._buffer if rep.t_start <= t <= rep.t_end]
            reason = hands_rejection(np.stack(frames), ex) if frames else None
            if reason is not None:
                return [RepRejected(rep.t_end, self.set_index, rep.t_start, reason, side, "posture")]
        # before the bar drift and visibility rules, whose rejections are reported: the skeleton of someone at the
        # camera is guessed from a half-seen body, so its drift and joints mean nothing
        size = self._torso_size(rep)
        if size is not None and size > self.config.max_torso_size:
            reason = f"torso {size:.2f} of the image height: someone right at the side camera, not lifting"
            return [RepRejected(rep.t_end, self.set_index, rep.t_start, reason, side, "too_close")]
        if ex.max_bar_drift is not None:
            drift = self._drift(rep)
            if drift > ex.max_bar_drift:  # nan (bar joint not seen) compares False: keep, as count_reps does
                reason = f"bar ({ex.drift_joint}) drifted {drift:.2f} torso lengths sideways"
                return [RepRejected(rep.t_end, self.set_index, rep.t_start, reason, side, "bar_drift")]
        if source == "2d" and self._outside_image(rep, side):
            reason = f"{side} {vertex_joint(ex.signal)} outside the image: the camera did not see the rep"
            return [RepRejected(rep.t_end, self.set_index, rep.t_start, reason, side, "outside_image")]
        x = self._torso_x(rep)
        margin = self.config.frame_edge_margin
        if x is not None and not margin <= x <= 1 - margin:
            reason = f"torso at {x:.0%} of the image width: at the edge of the side camera's image, not lifting"
            return [RepRejected(rep.t_end, self.set_index, rep.t_start, reason, side, "frame_edge")]
        each = ex.sides == "each"
        if each and self._is_mirror(rep.t_start, rep.t_end, side):
            self.ignored_mirror += 1  # the other arm's movement seen through this arm's keypoints
            return []
        self._dirty = True
        self._t_activity = rep.t_end
        if each or both:
            self._lanes[side].counted.append((rep.t_start, rep.t_end))
        if rep.partial:
            self._partial += 1
        else:
            self._count += 1
            if side in self._by_side:
                self._by_side[side] += 1
        by_side = dict(self._by_side) if each else None
        counted = RepCounted(rep.t_end, self.set_index, self._count, self._partial, rep, side, source, by_side)
        if self._late:  # counted now (count, set timing); sent with its metrics once its late moments are known
            self._held.append((counted, prev_end))
            return []
        return [replace(counted, metrics=self._measure(rep, side, prev_end=prev_end))]

    def _lane_of(self, side: str) -> _Lane:
        """The lane that counts `side`: its own for sides: each and both, otherwise the one lane."""
        if side in self._lanes:
            return self._lanes[side]
        return next(iter(self._lanes.values()))

    def _measure(
        self, rep: Rep, side: str, rest_peak: float | None = None, prev_end: float | None = None
    ) -> dict[str, float | None]:
        """The exercise's form checks on the side camera's buffered frames from MEASURE_LEAD_SECONDS before the rep to
        now (measures.py). prev_end: the t_end of the lane's previous cycle in this set, counted or not, which bounds a
        deadlift's floor.
        Frames with nobody in them are NaN and measure nothing."""
        checks = self.exercise.checks
        if not checks:
            return {}
        frames = self._rep_frames(rep, side, rest_peak, prev_end)
        return dict.fromkeys((c.key for c in checks), None) if frames is None else measure_checks(frames, checks)

    def _rep_frames(self, rep: Rep, side: str, rest_peak: float | None, prev_end: float | None) -> RepFrames | None:
        """What _measure measures on; None with no frame buffered since MEASURE_LEAD_SECONDS before the rep."""
        frames = [(t, kps) for t, kps in self._buffer if t >= rep.t_start - MEASURE_LEAD_SECONDS]
        if not frames:
            return None
        moments = {"start": rep.t_start, "far": rep.t_far, "end": rep.t_end, "rest_peak": rest_peak,
                   "leave_far": self._leave_far(self._lane_of(side), rep), "prev_end": prev_end}  # fmt: skip
        return RepFrames(
            t=np.array([t for t, _ in frames]),
            kps=np.stack([kps for _, kps in frames]),
            side=side if side in SIDES else None,
            moments=moments,
            min_conf=self.exercise.min_conf,
        )

    def _leave_far(self, lane: _Lane, rep: Rep) -> float | None:
        """The last frame from t_far to t_end whose smoothed signal is within LEAVE_FAR_FRACTION of the rest-far band
        of the rep's extreme: when the rep left its far end (a deadlift leaving lockout, after any hold there). The
        extreme is the lane's smoothed value, as its history is."""
        c = self.exercise.counter
        near = LEAVE_FAR_FRACTION * abs(c.rest_threshold - c.far_threshold)
        times = [t for t, v in lane.history
                 if rep.t_far <= t <= rep.t_end and not math.isnan(v) and abs(v - rep.extreme) <= near]  # fmt: skip
        return times[-1] if times else None

    def _rest_peak(self, lane: _Lane, t_end: float) -> tuple[float | None, bool]:
        """The time of the lane's rest-side extreme since t_end (a press's lockout), and whether it has passed: the
        two newest samples since are both back from it by at least PEAK_DROP_FRACTION of the rest-far band, so the
        jitter of a plateau does not pass it; a plateau is passed by HOLD_SECONDS or the next rep (_release)."""
        c = self.exercise.counter
        sign = 1.0 if c.rest_side == "high" else -1.0
        drop = PEAK_DROP_FRACTION * abs(c.rest_threshold - c.far_threshold)
        seen = [(t, sign * v) for t, v in lane.history if t >= t_end and not math.isnan(v)]
        if not seen:
            return None, False
        i = max(range(len(seen)), key=lambda k: seen[k][1])  # the first of equal values
        later = seen[i + 1 :]
        return seen[i][0], len(later) >= 2 and all(v <= seen[i][1] - drop for _, v in later[-2:])

    def _release(self, t: float, force: bool = False) -> list[CounterEvent]:
        """Held reps, with their metrics, once each late moment they need is known or timed out (LATE_TIMEOUTS):
        rest_peak passed (_rest_peak), bar_on_floor seen in the frames so far. Also when the next rep has reached its
        far end (whatever was to come after this one is over, and the next rep's own events come later), or with
        `force` (a reset or the end of a recording). Leaving rest is not enough: the smoothed signal jitters across
        rest_threshold just after t_end (deadlifts: 114.6 -> 116.4 deg on 3 of 27 pulls), which sent those
        reps before the bar landed, without a lowering. A moment still unknown then is None, and so is any check that
        needs it. In the order counted: a rep still waiting keeps the later ones (sides: each: the other arm's) waiting
        behind it."""
        out: list[CounterEvent] = []
        while self._held:
            counted, prev_end = self._held[0]
            rep, lane = counted.rep, self._lane_of(counted.side)
            peak, passed = self._rest_peak(lane, rep.t_end)
            frames = self._rep_frames(rep, counted.side, peak, prev_end)
            next_rep = lane.counter.phase == "far"
            if not (force or next_rep or all(self._known(m, t - rep.t_end, passed, frames) for m in self._late)):
                break
            checks = self.exercise.checks
            metrics = dict.fromkeys((c.key for c in checks), None) if frames is None else measure_checks(frames, checks)
            out.append(replace(counted, metrics=metrics))
            self._held.pop(0)
        return out

    @staticmethod
    def _known(name: str, age: float, peak_passed: bool, frames: RepFrames | None) -> bool:
        """Is late moment `name` known, or no longer waited for, `age` seconds after the rep's t_end?"""
        if age >= LATE_TIMEOUTS[name]:
            return True
        if name == "rest_peak":
            return peak_passed
        return frames is not None and moment(frames, name) is not None

    def tick(self, now: float) -> list[CounterEvent]:
        """Held reps whose wait is over by the wall clock `now` (Unix seconds, the clock of frame times), less
        FRAME_DELAY_SECONDS: a rep is released when a frame comes, so without this one held when the side camera
        stalls would wait for the next frame or reset. A late moment not seen by then is None."""
        return self._release(now - FRAME_DELAY_SECONDS)

    def flush(self, t: float) -> list[CounterEvent]:
        """Send every held rep now, without ending the set: the end of a recording (count_live)."""
        return self._release(t, force=True)

    def reset(self, t: float, reason: str = "command") -> list[CounterEvent]:
        """End the current set: any held rep first, then SetIdle if the set had reps (and the next set number); then
        start over as at the start."""
        events: list[CounterEvent] = self._release(t, force=True)
        by_side = dict(self._by_side) if self.exercise.sides == "each" else None
        if self._dirty or reason == "person_absent":
            # the next set may be seen from the other side. Not when an empty set's timer runs out: a fresh choice is
            # made from one frame and kept by the switch margin, and the choice so far is the better one.
            self._selector.reset()
        if self._dirty:
            events.append(SetIdle(t, self.set_index, reason, self._count, self._partial, by_side))
            self.set_index += 1
        self._start_set()
        self._t_activity = t
        return events

    def _maybe_reset(self, t: float) -> list[CounterEvent]:
        c = self.config
        switching = self.exercise.sides == "each" and self._dirty and min(self._by_side.values()) == 0
        set_gap = self.exercise.set_gap_seconds or c.set_gap_seconds
        if self._dirty and any(lane.counter.cycle_too_long(t) for lane in self._lanes.values()):
            # An exercise's longer gap is for resets at rest between reps (a deadlift's on the floor). A lifter out of
            # rest for longer than any rep (stood up from the bar: once the deadlift's 15 s then ran from
            # standing up, 17 s after the last pull) is not resetting: the usual gap, and the lane settles 8 s into
            # its phase (standing). Only in a set with reps: before the first, nothing is ended, and a restart would
            # turn a too-long pull into one started at the far end.
            set_gap = min(set_gap, c.set_gap_seconds)
        gap = c.switch_gap_seconds if switching else set_gap
        absent = c.switch_gap_seconds if switching else c.absent_seconds
        if self._t_seen is not None and self._t_seen > self._t_activity and t - self._t_seen >= absent:
            return self.reset(t, "person_absent")
        if t - self._t_activity >= gap and all(lane.settled(t, set_gap) for lane in self._lanes.values()):
            return self.reset(t, "no_rep")
        return []

    def _is_mirror(self, t_start: float, t_end: float, side: str) -> bool:
        """sides: each and both: is this cycle (a rep from t_start to t_end, or a rejected one) the other arm's movement
        seen through this arm's keypoints?

        Pose models often draw the hidden far arm over the working one, a few frames apart and jittery. Causal, with
        no added delay, a movement counts at most once:
        1. a rep the other lane already counted overlaps this one in time and the two signals correlate
           (>= mirror_corr) over both reps' span: the same movement, already counted. The span, not just the overlap:
           6 frames apart, the overlap cuts the two movements at different phases (0.38 there, 0.66 over the span).
        2. otherwise, the other arm has moved more lately (_Lane.activity: range x confidence) and its signal followed
           this one over this rep: it is the working arm, still finishing the movement; it counts when it completes
           (by 1, this rep is not there to stop it). Without this the less confident mirror would count whenever it
           completes first.
        Arms that take turns (alternating curls: left, right, left; even 75% overlapping) are anti-correlated, so
        both are counted, concurrently, each by its own lane. Both arms curling together would count once, not per
        arm: two-arm curls are not counted per arm (curls are alternating, Decision 19).
        sides: both (a bench press): the arms always move together, so a cycle overlapping a counted one of the
        other arm is that press, and otherwise the press belongs to the arm that moved more around it (_span), the near
        one; the far arm, hidden and squeezed by perspective, counts a press only where the near arm
        did not move (not seen) or did not count it. Its short view of a full press (partial) is never reported.
        """
        other = "right" if side == "left" else "left"
        mine, theirs = self._lanes[side], self._lanes[other]
        if self.exercise.sides == "both":
            # The arms move together, so no correlation test (it lets alternating curls count both arms; the near
            # arm's glitch frames at the bottom of a heavy press cut it to 0.57 and a press counted twice). From a
            # little before the cycle, so each arm's lockout is in: a cycle starts at its own rest threshold, which
            # cuts the near arm's top off. (The 1.5 s activity window at a cycle's end can favour the arm that lags,
            # still nearer its bottom: each arm waited for the other and the press counted on neither.)
            if any(t0 < t_end and t_start < t1 for t0, t1 in theirs.counted):
                return True
            # The other arm owns this press only if it saw it: seen through most of it, and moving more where both
            # were seen (an arm unseen through a touch-and-go press would otherwise win on its previous one, just
            # before).
            cycle = theirs.window(t_start, t_end)
            if not cycle or sum(not math.isnan(v) for v in cycle.values()) < self.config.min_seen_fraction * len(cycle):
                return False
            lo = t_start - self.config.span_lead_seconds
            a, b = mine.window(lo, t_end), theirs.window(lo, t_end)
            both_seen = [t for t in a if t in b and not (math.isnan(a[t]) or math.isnan(b[t]))]
            return _span({t: b[t] for t in both_seen}) > _span({t: a[t] for t in both_seen})
        for t0, t1 in theirs.counted:
            if t0 < t_end and t_start < t1:
                lo, hi = min(t0, t_start), max(t1, t_end)
                if _correlation(mine.window(lo, hi), theirs.window(lo, hi)) >= self.config.mirror_corr:
                    return True
        if theirs.activity <= mine.activity:
            return False
        corr = _correlation(mine.window(t_start, t_end), theirs.window(t_start, t_end))
        return corr >= self.config.mirror_corr  # nan (the other arm unseen) compares False: a real rep

    def _outside_image(self, rep: Rep, side: str) -> bool:
        """Was the rep's moving joint (the signal's vertex on its side, confident) outside the image in more than
        outside_image_fraction of its frames? Only the vertex: a static end joint just past the edge (the ankles of a
        lifter framed tightly at the feet) does not make the rep unseen. A lifter walking out takes the vertex out."""
        if self.frame_size is None or side not in SIDES:
            return False
        width, height = self.frame_size
        j = KP[f"{side}_{vertex_joint(self.exercise.signal)}"]
        frames = [kps[j] for t, kps in self._buffer if rep.t_start <= t <= rep.t_end]
        if not frames:
            return False
        x, y, conf = np.stack(frames).T
        with np.errstate(invalid="ignore"):
            outside = (conf >= self.exercise.min_conf) & ((x < 0) | (x > width) | (y < 0) | (y > height))
        return int(outside.sum()) > self.config.outside_image_fraction * len(frames)

    def _torso_x(self, rep: Rep) -> float | None:
        """Where the torso was across the image during the rep, as a fraction of its width: per frame the mean x of the
        confident shoulders and hips of the side camera's keypoints, then the median over the rep's frames. None
        without the frame size or a confident torso in any frame."""
        if self.frame_size is None:
            return None
        torso = [KP[f"{s}_{j}"] for s in SIDES for j in ("shoulder", "hip")]
        xs = []
        for t, kps in self._buffer:
            if rep.t_start <= t <= rep.t_end:
                pts = kps[torso]
                with np.errstate(invalid="ignore"):
                    ok = pts[:, 2] >= self.exercise.min_conf  # NOBODY frames are NaN: skipped
                if ok.any():
                    xs.append(float(pts[ok, 0].mean()))
        return float(np.median(xs)) / self.frame_size[0] if xs else None

    def _torso_size(self, rep: Rep) -> float | None:
        """How big the torso was in the image during the rep, as a fraction of its height: per frame the mean length of
        the side camera's confident shoulder-hip pairs, then the median over the rep's frames. None without the frame
        size or a confident shoulder-hip pair in any frame."""
        if self.frame_size is None:
            return None
        pairs = [(KP[f"{s}_shoulder"], KP[f"{s}_hip"]) for s in SIDES]
        lengths = []
        for t, kps in self._buffer:
            if rep.t_start <= t <= rep.t_end:
                seen = [
                    math.dist(kps[a, :2], kps[b, :2])
                    for a, b in pairs
                    if kps[a, 2] >= self.exercise.min_conf and kps[b, 2] >= self.exercise.min_conf  # NOBODY: NaN, False
                ]
                if seen:
                    lengths.append(sum(seen) / len(seen))
        return float(np.median(lengths)) / self.frame_size[1] if lengths else None

    def _drift(self, rep: Rep) -> float:
        frames = [(t, kps) for t, kps in self._buffer if rep.t_start <= t <= rep.t_end]
        if not frames:
            return math.nan
        seq = KeypointSequence(
            t=np.array([f[0] for f in frames]), kps=np.stack([f[1] for f in frames]), width=0, height=0
        )
        return bar_drift(seq, rep.t_start, rep.t_end, self.exercise.min_conf, self.exercise.drift_joint)


def _span(values: dict[float, float]) -> float:
    """How far a signal moved: its robust range (5th to 95th percentile, so one glitch frame does not widen it); 0
    with fewer than two values."""
    v = [x for x in values.values() if not math.isnan(x)]
    if len(v) < 2:
        return 0.0
    lo, hi = np.percentile(v, [5.0, 95.0])
    return float(hi - lo)


def _correlation(a: dict[float, float], b: dict[float, float]) -> float:
    """Pearson correlation of two lanes' values on the frames both have; nan with fewer than 5, 0 if one is flat."""
    common = [t for t in a if t in b and not math.isnan(a[t]) and not math.isnan(b[t])]
    if len(common) < 5:
        return math.nan
    x, y = np.array([a[t] for t in common]), np.array([b[t] for t in common])
    if x.std() < 1e-6 or y.std() < 1e-6:
        return 0.0
    return float(np.corrcoef(x, y)[0, 1])


def count_live(
    seq: KeypointSequence, exercise: ExerciseConfig, config: LiveConfig = LiveConfig()
) -> list[CounterEvent]:
    """Run the live counter over a recorded sequence, frame by frame, from the 2D side view."""
    frame_size = (seq.width, seq.height) if seq.width > 0 and seq.height > 0 else None
    counter = LiveCounter(exercise, config, frame_size)
    events: list[CounterEvent] = []
    for t, kps in zip(seq.t, seq.kps):
        person = None if np.isnan(kps).all() else kps
        events += counter.update(float(t), side_values(kps, exercise.signal), person)
    if len(seq.t):  # a rep held for its lockout at the end of the recording is still counted
        events += counter.flush(float(seq.t[-1]))
    return events
