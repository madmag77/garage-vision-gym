"""The workout state machine (spec §4, §5). Pure: commands and vision events go in with the current time, effects
(effects.py) come out. States: idle -> watching (a session, no exercise) -> active (an exercise, no set) <-> set (a
set in progress). See the M3 plan's Decisions 2-5 for the rules."""

from __future__ import annotations

import copy
import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field

from gymcore.autofill import next_weight
from gymcore.coaching import Coaching, aims, judge_rep, last_set_summary, unknown_targets
from gymcore.config import Timing
from gymcore.effects import (
    BlockClosed,
    BlockOpened,
    JobQueued,
    Notice,
    RecordingSaved,
    RepAdded,
    SessionClosed,
    SessionOpened,
    SetClosed,
    SetDiscarded,
    SetOpened,
    SetVisionReset,
    SetWeight,
    VisionCommand,
    VisionMode,
)
from gymcore.exercises import ExerciseInfo
from gymcore.timeutil import iso
from gymcore.vision_events import ModeEvent, RecordingEvent, RepEvent, RepRejectedEvent, SetIdleEvent

log = logging.getLogger(__name__)
SIDES = ("left", "right")
STRAY_REP_S = 5.0  # after core ends a set with reset_set, reps vision counted in it before the reset are dropped
# Rejections that are not reps the lifter tried, so no "Not counted" notice: posture (arm movement while standing:
# picking up, switching dumbbells, picking a plate up off the floor), frame_edge (someone at the edge of the side
# camera's image: walking past, loading plates, racking) and too_close (someone standing right at the side camera).
QUIET_REJECTIONS = frozenset({"posture", "frame_edge", "too_close"})
RESTORE_GRACE_S = 5.0  # after a restore the backstop waits this long: vision's queued events come first
HR_KEEP_S = 900.0  # heart-rate readings kept in memory: a set (a manual one: 10 minutes at most) and 30 s before it
HR_START_S = 30.0  # a set's hr_start: the latest reading at most this long before the set began


class NoSession(Exception):
    """No workout in progress."""


class UnknownExercise(Exception):
    """Not in the exercise catalogue."""


class Conflict(Exception):
    """The change conflicts with what core holds: the workout in progress, or a past session's linked health workout."""


@dataclass(frozen=True)
class HeartRate:
    """A reading from the Watch: `bpm` at `t` (the reading's own time, Unix seconds)."""

    t: float
    bpm: int

    def __deepcopy__(self, memo) -> HeartRate:
        return self  # immutable: Workout.copy shares the readings instead of copying each


def set_heart_rate(readings: tuple[HeartRate, ...], started: float, ended: float) -> tuple[int | None, ...]:
    """A set's (hr_start, hr_avg, hr_max) from readings sorted by t (heart-rate spec §2). hr_start: the latest reading
    at or before the set's start if it is at most HR_START_S older, else the first in the set; hr_avg: the mean of
    the readings with t in [started, ended], rounded half up; hr_max: their maximum. All None with none in the set."""
    inside = [r.bpm for r in readings if started <= r.t <= ended]
    if not inside:
        return None, None, None
    before = [r.bpm for r in readings if started - HR_START_S <= r.t <= started]
    start = before[-1] if before else inside[0]
    return start, (2 * sum(inside) + len(inside)) // (2 * len(inside)), max(inside)


@dataclass
class SetRec:
    id: uuid.UUID
    position: int
    weight_kg: float | None
    weight_source: str
    started_t: float
    reps: int = 0
    partial_reps: int = 0
    by_side: dict[str, int] | None = None  # per-side exercises only
    last_t: float = 0.0  # t_end of the last rep, full or partial
    n_events: int = 0  # the last rep row's position (full or partial): the next rep's position - 1
    ended_t: float | None = None
    vision_set: int | None = None  # vision's set number while open (saved with the set; None: adopt the next rep's)
    vision_counts: tuple[int, int] | None = None  # vision's (count, partial_count) at the last rep taken
    rest_before: float | None = None  # the workout's rest_since when this set opened: back if it is discarded
    clip: str = ""
    judged: list[dict] = field(default_factory=list)  # each full rep's metrics (judge_rep), for the last-set summary
    distance_m: float | None = None  # a manual set's number: metres (measure distance) or seconds (measure time)
    duration_s: float | None = None
    hr_start: int | None = None  # set_heart_rate's, when the set closed
    hr_avg: int | None = None
    hr_max: int | None = None

    def view(self, is_open: bool) -> dict:
        return {
            "id": str(self.id), "position": self.position, "weight_kg": self.weight_kg,
            "weight_source": self.weight_source, "reps": self.reps, "partial_reps": self.partial_reps,
            "reps_by_side": dict(self.by_side) if self.by_side is not None else None,
            "distance_m": self.distance_m, "duration_s": self.duration_s, "hr_start": self.hr_start,
            "hr_avg": self.hr_avg, "hr_max": self.hr_max, "started_at": iso(self.started_t),
            "ended_at": iso(self.ended_t), "open": is_open,
        }  # fmt: skip


@dataclass
class Block:
    id: uuid.UUID
    exercise: ExerciseInfo
    position: int
    started_t: float
    coaching: Coaching | None = None  # read when the exercise was chosen (a change applies from the next choice)


def _warn_stale_targets(b: Block) -> None:
    """Log a block's coaching targets that are not checks of its exercise (an old record's min_lower_s): they judge
    nothing (coaching.aims). A new version with one is refused, so only a record stored before the checks has one."""
    if b.coaching is not None and (stale := unknown_targets(b.exercise.checks, b.coaching.targets)):
        log.warning("coaching for %s has targets that are not its checks, ignored: %s", b.exercise.slug,
                    ", ".join(stale))  # fmt: skip


@dataclass(frozen=True)
class PastSet:
    position: int
    weight_kg: float | None
    reps: int
    reps_by_side: dict | None
    distance_m: float | None = None
    duration_s: float | None = None


@dataclass(frozen=True)
class LastSession:
    """An exercise's sets in the most recent earlier session that had it."""

    started_t: float
    sets: tuple[PastSet, ...]


@dataclass
class Restored:
    """An open session as store.load_open reads it back from Postgres."""

    session_id: uuid.UUID
    started_t: float
    n_blocks: int
    block: Block | None
    open_set: SetRec | None
    today: dict[str, list[SetRec]]  # slug -> today's closed sets of that exercise, from every block, in order
    last_session: LastSession | None
    last_activity: float
    rest_since: float | None
    last_closed: SetRec | None = None  # the current block's last closed set, with its full reps' metrics
    earlier_sessions: tuple[LastSession, ...] = ()  # the sessions before last_session's, newest first


class Workout:
    def __init__(
        self,
        exercises: dict[str, ExerciseInfo],
        timing: Timing = Timing(),
        new_id: Callable[[], uuid.UUID] = uuid.uuid4,
    ) -> None:
        self.exercises, self.timing, self._new_id = exercises, timing, new_id
        self._reset()

    def _reset(self) -> None:
        self.session_id: uuid.UUID | None = None
        self.started_t: float | None = None
        self.block: Block | None = None
        self.n_blocks = 0
        self.open_set: SetRec | None = None
        self.pending: tuple[float, str] | None = None  # (kg, source) given with no set open, for the next one
        self.today: dict[str, list[SetRec]] = {}  # slug -> today's closed sets of that exercise, from every block
        self.last_session: LastSession | None = None  # for the current block's exercise
        self.earlier_sessions: tuple[LastSession, ...] = ()  # the two sessions with it before last_session's
        self.last_activity: float | None = None
        self.rest_since: float | None = None
        self.last_set: SetRec | None = None  # the current block's last closed set: the view's last_set
        self.notice: tuple[str, float] | None = None
        self.last_rep_t: float | None = None
        self.ending: tuple[int, float] | None = None  # (vision set, when) of a set core just ended with reset_set
        self.backstop_from: float | None = None  # no backstop before this (just restored)
        self.heart_rates: tuple[HeartRate, ...] = ()  # the last HR_KEEP_S of the Watch's readings, by t (memory only)
        self.hr_latest: HeartRate | None = None  # the newest reading: the view's heart_rate
        self.hr_from: float | None = None  # the readings are complete from here: a set that began earlier gets none

    def copy(self) -> Workout:
        """An independent copy (the service runs each step on one and keeps it only once its effects are saved). The
        catalogue, timing and id source are shared."""
        memo = {id(self.exercises): self.exercises, id(self.timing): self.timing, id(self._new_id): self._new_id}
        memo.update({id(info): info for info in self.exercises.values()})
        return copy.deepcopy(self, memo)

    @property
    def state(self) -> str:
        if self.session_id is None:
            return "idle"
        if self.block is None:
            return "watching"
        return "active" if self.open_set is None else "set"

    def _require_session(self) -> None:
        if self.session_id is None:
            raise NoSession("no workout in progress")

    # commands ------------------------------------------------------------------------------------------------

    def start(self, now: float) -> list:
        if self.session_id is not None:
            return []
        self.session_id, self.started_t, self.last_activity = self._new_id(), now, now
        self.hr_from = now
        return [SessionOpened(self.session_id, now), VisionMode("watching", None)]

    def select_exercise(self, slug: str, now: float, last: LastSession | None = None,
                        coaching: Coaching | None = None, earlier: tuple[LastSession, ...] = ()) -> list:  # fmt: skip
        """Open a block of the exercise with its coaching record as it is now (its cues, and numbers in place of its
        checks' YAML aims); choosing the exercise in progress again changes nothing, the record included."""
        self._require_session()
        if slug not in self.exercises:
            raise UnknownExercise(slug)
        self.last_activity = now
        if self.block is not None and self.block.exercise.slug == slug:
            return []
        out = self._close_set(reset_vision=False, now=now)  # vision's mode change ends its set anyway
        if self.block is not None:
            out.append(BlockClosed(self.block.id, now))
        self.n_blocks += 1
        info = self.exercises[slug]
        self.block = Block(self._new_id(), info, self.n_blocks, now, coaching)
        _warn_stale_targets(self.block)
        self.last_session = last
        self.earlier_sessions = earlier
        self.last_set = None  # the summary belongs to the exercise it was done in
        self.pending = None  # a weight given for the last exercise is not this one's
        self.ending = None  # vision's set numbers start again with its new mode
        mode = VisionMode("active", slug) if info.counted else VisionMode("watching", None)  # nothing to count
        out += [BlockOpened(self.block.id, self.session_id, slug, self.n_blocks, now), mode]
        return out

    def end(self, now: float, reason: str) -> list:
        self._require_session()
        ended = self.last_activity if reason == "timeout" else now
        out = self._close_set(reset_vision=False, now=ended)
        if self.block is not None:
            out.append(BlockClosed(self.block.id, ended))
        sid = self.session_id
        out += [SessionClosed(sid, ended, reason, now), VisionMode("off", None), JobQueued("analysis", sid)]
        self._reset()
        return out

    def set_weight(self, kg: float, source: str, now: float) -> list:
        """A change applies to the set in progress, otherwise to the next set; then it stays for every later set of the
        exercise today until another is given (spec §4, _next_weight)."""
        self._require_session()
        if self.block is None:
            raise Conflict("choose an exercise first: a weight belongs to an exercise's set")
        if not 0 <= kg <= 500:
            raise ValueError(f"weight {kg} kg is out of range (0-500)")
        self.last_activity = now
        if self.open_set is not None:
            self.open_set.weight_kg, self.open_set.weight_source = kg, source
            return [SetWeight(self.open_set.id, kg, source)]
        self.pending = (kg, source)
        return []

    def end_set(self, now: float) -> list:
        """The dashboard's End set button."""
        self._require_session()
        self.last_activity = now
        return self._close_set(reset_vision=True, now=now)

    def start_set(self, now: float) -> list:
        """Start set, for a manual exercise (vision counts nothing for it): the set and its clip start now. End set
        (or another exercise, the workout's end, or manual_set_max_s) ends it."""
        self._require_session()
        b = self.block
        if b is None or b.exercise.counted:
            raise Conflict("Start set is for exercises the cameras don't count: choose one first")
        if self.open_set is not None:
            raise Conflict("a set is already in progress")
        self.last_activity = now
        kg, source = self._next_weight()
        self.pending = None
        s = SetRec(id=self._new_id(), position=len(self.today.get(b.exercise.slug, [])) + 1, weight_kg=kg,
                   weight_source=source, started_t=now, last_t=now)  # fmt: skip
        s.clip, s.rest_before = f"{self.session_id}/{s.id}", self.rest_since
        self.open_set, self.rest_since = s, None
        return [SetOpened(s.id, b.id, s.position, kg, source, now), self._record_start(s)]

    def heart_rate(self, bpm: int, t: float, now: float) -> list:
        """A reading from the Watch (POST /sessions/current/heart-rate): kept in memory for the view and the numbers of
        the set it falls in, never stored as it arrives (no effects). Readings older than HR_KEEP_S go. Not activity
        for the 20-minute timeout (as a rejected rep is not): a Watch left on in an empty gym keeps nothing open."""
        self._require_session()
        keep_from = now - HR_KEEP_S
        kept = [r for r in self.heart_rates if r.t >= keep_from and r.t != t]
        if t >= keep_from:
            reading = HeartRate(t, bpm)
            kept.append(reading)
            if self.hr_latest is None or t >= self.hr_latest.t:
                self.hr_latest = reading
        self.heart_rates = tuple(sorted(kept, key=lambda r: r.t))
        return []

    def tick(self, now: float) -> list:
        """Called about once a second: the set backstop and the 20-minute session timeout."""
        out: list = []
        s = self.open_set
        if s is not None and not self.block.exercise.counted:
            ends = s.started_t + self.timing.manual_set_max_s
            if now >= ends:  # End was forgotten: closed at the limit, its seconds the limit
                out += self._close_set(reset_vision=False, now=ends)
        elif s is not None and (self.backstop_from is None or now >= self.backstop_from):
            switching = s.by_side is not None and sum(1 for n in s.by_side.values() if n) == 1
            set_gap = self.block.exercise.set_gap_s or self.timing.set_gap_s  # the exercise's own, as vision's
            gap = (self.timing.switch_gap_s if switching else set_gap) + self.timing.grace_s
            if now - s.last_t > gap:
                out += self._close_set(reset_vision=True, now=now)
        if self.timed_out(now):
            out += self.end(now, "timeout")
        return out

    def timed_out(self, now: float) -> bool:
        """The session has been idle longer than the 20-minute timeout (the next tick ends it)."""
        return self.session_id is not None and now - self.last_activity > self.timing.idle_timeout_s

    def restore(self, r: Restored, now: float) -> list:
        """Continue an open session read back from Postgres (core restarted mid-workout). A restored open set keeps
        vision's set number and counts, so vision's resends and its next set are told apart as before. The backstop
        waits RESTORE_GRACE_S: after a long outage vision's queued events (its set_idle for this set) come first,
        rather than a reset_set that would land in the middle of the set vision is counting now. Heart-rate readings
        start again from now: a set open across the restart gets no heart-rate numbers.

        Returns the vision commands a crash may have lost: for an open set, its record_start (vision keeps a clip it
        is already recording when its start comes again); when no set is open, the last closed set's record_stop
        (vision ignores a stop for a clip it has already ended)."""
        self._reset()
        self.backstop_from = now + RESTORE_GRACE_S
        self.hr_from = now  # readings from before the restart are gone (Core._reload keeps them on a reload)
        self.session_id, self.started_t, self.n_blocks = r.session_id, r.started_t, r.n_blocks
        self.block, self.open_set, self.today = r.block, r.open_set, r.today
        self.last_session, self.last_activity, self.rest_since = r.last_session, r.last_activity, r.rest_since
        self.last_set = r.last_closed
        self.earlier_sessions = r.earlier_sessions
        if r.block is not None:
            _warn_stale_targets(r.block)
        if r.open_set is not None:
            return [self._record_start(r.open_set)]
        closed = [s for sets in r.today.values() for s in sets if s.ended_t is not None]
        if not closed:
            return []
        last = max(closed, key=lambda s: s.ended_t)
        t_to = round(last.last_t + self.timing.post_roll_s, 3)
        return [VisionCommand({"command": "record_stop", "clip": last.clip, "t_to": t_to, "discard": False})]

    # vision events -------------------------------------------------------------------------------------------

    def on_vision(self, event, now: float) -> list:
        if isinstance(event, RepEvent):
            return self._on_rep(event, now)
        if isinstance(event, SetIdleEvent):
            return self._on_set_idle(event)
        if isinstance(event, RepRejectedEvent):
            return self._on_rejected(event, now)
        if isinstance(event, RecordingEvent):
            return self._on_recording(event)
        if isinstance(event, ModeEvent):
            return self._on_mode(event)
        return []

    def _counting(self, exercise: str) -> bool:
        return self.block is not None and self.block.exercise.slug == exercise

    def _stale(self, e: RepEvent, now: float) -> bool:
        """A rep core must not count (Decision 2): one vision sent again because core's answer was late (its set,
        count and partial_count are not newer than the last rep taken), or one vision counted in a set core has just
        ended with reset_set, before the reset reached it."""
        s = self.open_set
        if s is not None and s.vision_set == e.set and s.vision_counts is not None:
            count, partial = s.vision_counts
            if e.count <= count and e.partial_count <= partial:
                return True
        if self.ending is not None:
            number, since = self.ending
            if e.set == number and now - since < STRAY_REP_S:
                return True
            self.ending = None  # vision has moved on to a new set (or it restarted long after)
        return False

    def _on_rep(self, e: RepEvent, now: float) -> list:
        if not self._counting(e.exercise) or self._stale(e, now):
            return []
        self.last_activity = now
        out: list = []
        s = self.open_set
        if s is not None and s.vision_set is not None and s.vision_set != e.set:
            out += self._close_set(reset_vision=False)  # vision moved on to a new set by itself
            s = None
        if s is None:
            out += self._open_set(e)
            s = self.open_set
        elif s.vision_set is None:
            s.vision_set = e.set
        s.vision_counts = (e.count, e.partial_count)
        s.n_events += 1
        metrics = judge_rep(self._checks(), e.metrics)
        if e.partial:
            s.partial_reps += 1
        else:
            s.reps += 1
            s.judged.append(metrics)
            if s.by_side is not None and e.side in s.by_side:
                s.by_side[e.side] += 1
        s.last_t = max(s.last_t, e.t_end)
        self.last_rep_t = e.t
        by_side = dict(s.by_side) if s.by_side is not None else None
        out.append(RepAdded(self._new_id(), s.id, s.n_events, e.t_start, e.t_far, e.t_end, e.partial, e.side,
                            e.source, s.reps, s.partial_reps, by_side, s.vision_set, s.vision_counts,
                            metrics))  # fmt: skip
        return out

    def _checks(self) -> tuple:
        """The current exercise's form checks with its coaching record's aims (read when it was chosen)."""
        b = self.block
        return aims(b.exercise.checks, b.coaching.targets if b.coaching is not None else {})

    def _open_set(self, e: RepEvent) -> list:
        kg, source = self._next_weight()
        self.pending = None
        b = self.block
        s = SetRec(
            id=self._new_id(), position=len(self.today.get(b.exercise.slug, [])) + 1, weight_kg=kg,
            weight_source=source, started_t=e.t_start,
            by_side={side: 0 for side in SIDES} if b.exercise.per_side else None, last_t=e.t_end, vision_set=e.set,
        )  # fmt: skip
        s.clip, s.rest_before = f"{self.session_id}/{s.id}", self.rest_since
        self.open_set, self.rest_since = s, None
        return [SetOpened(s.id, b.id, s.position, kg, source, e.t_start), self._record_start(s)]

    def _record_start(self, s: SetRec) -> VisionCommand:
        """The set's clip from pre_roll_s before its first rep (s.started_t is that rep's t_start)."""
        t_from = round(s.started_t - self.timing.pre_roll_s, 3)
        return VisionCommand({"command": "record_start", "clip": s.clip, "t_from": t_from})

    def _next_weight(self) -> tuple[float | None, str]:
        if self.pending is not None:
            return self.pending
        if self.block.exercise.category == "bodyweight":  # its weight is added weight: only when given
            return None, "auto"
        history = [p.weight_kg for p in self.last_session.sets] if self.last_session is not None else []
        done = self.today.get(self.block.exercise.slug, [])
        given = next((x.weight_kg for x in reversed(done) if x.weight_source != "auto"), None)  # a given one stays
        return next_weight(history, [x.weight_kg for x in done], given), "auto"

    def _close_set(self, reset_vision: bool, now: float | None = None) -> list:
        """Close the open set. reset_vision (End set and the backstop, which pass `now`): vision starts a new set too,
        and reps it counted in this one before the reset reaches it are dropped (`ending`). A manual set ends at `now`
        (the set's start, if none is given) with its default number (_finish_manual)."""
        s = self.open_set
        if s is None:
            return []
        self.open_set = None
        manual = not self.block.exercise.counted
        if manual:
            self._finish_manual(s, s.started_t if now is None else now)
        t_to = round(s.last_t + self.timing.post_roll_s, 3)
        if s.reps == 0 and not manual:  # only partial reps: not a set
            if s.weight_source != "auto":
                self.pending = (s.weight_kg, s.weight_source)  # the weight given for it is the next set's
            self.rest_since = s.rest_before  # still resting since the last real set
            out: list = [
                SetDiscarded(s.id),
                VisionCommand({"command": "record_stop", "clip": s.clip, "t_to": t_to, "discard": True}),
            ]
        else:
            s.ended_t = s.last_t
            s.hr_start, s.hr_avg, s.hr_max = hr = self._set_heart_rate(s)
            self.today.setdefault(self.block.exercise.slug, []).append(s)
            self.rest_since = s.ended_t
            self.last_set = None if manual else s  # the form summary is for counted sets
            by_side = dict(s.by_side) if s.by_side is not None else None
            out = [
                SetClosed(s.id, s.ended_t, s.reps, s.partial_reps, by_side, s.distance_m, s.duration_s, *hr),
                VisionCommand({"command": "record_stop", "clip": s.clip, "t_to": t_to, "discard": False}),
            ]
        if reset_vision and not manual:  # vision counts nothing for a manual exercise
            out.append(VisionCommand({"command": "reset_set"}))
            if s.vision_set is not None and now is not None:
                self.ending = (s.vision_set, now)
        return out

    def _finish_manual(self, s: SetRec, end: float) -> None:
        """A manual set's end and default number: the measured seconds (rounded, at least 1), else the exercise's last
        number (_last_number). The lifter corrects it afterwards (PATCH /sets/{id})."""
        s.last_t = max(end, s.started_t)
        measure = self.block.exercise.measure
        if measure == "time":
            s.duration_s = float(max(1, round(s.last_t - s.started_t)))
        elif measure == "distance":
            s.distance_m = self._last_number("distance_m") or 0.0
        else:
            s.reps = int(self._last_number("reps") or 0)

    def _last_number(self, key: str) -> float | None:
        """The exercise's last set's number (`reps` or `distance_m`): today's, else its last session's."""
        done = self.today.get(self.block.exercise.slug, [])
        if done:
            return getattr(done[-1], key)
        if self.last_session is not None and self.last_session.sets:
            return getattr(self.last_session.sets[-1], key)
        return None

    def _set_heart_rate(self, s: SetRec) -> tuple[int | None, ...]:
        """The closing set's heart-rate numbers; none when the readings don't reach back to its start (it began before
        a core restart, hr_from)."""
        if self.hr_from is None or s.started_t < self.hr_from:
            return None, None, None
        return set_heart_rate(self.heart_rates, s.started_t, s.ended_t)

    def _on_set_idle(self, e: SetIdleEvent) -> list:
        if e.reason == "command":  # vision applied a reset_set core sent: core closed that set already
            if self.ending is not None and self.ending[0] == e.set:
                self.ending = None  # no more reps of that vision set can come
            return []
        s = self.open_set
        if s is None or not self._counting(e.exercise) or s.vision_set != e.set:
            return []
        return self._close_set(reset_vision=False)

    def _on_mode(self, e: ModeEvent) -> list:
        """Vision changed mode (core asked, or it restarted and core's link sent the mode again): a new counter whose
        set numbers start at 1 again. The open set adopts the next rep's set number, as after a restore.

        With a set open, vision restarted (core changes mode only with no set open): its clip of the set ended with
        the old process, so the set's record_start goes again and vision records the rest as the clip's next part.
        Vision sends its mode event once its cameras are up, so this also covers core and vision both restarting
        (core's startup record_start reached vision while it was still off).

        The reset is stored with the set (SetVisionReset): a reload after a failed save, or a restarted core, would
        otherwise bring back the old counter's set number and counts and drop the new counter's reps as resends."""
        self.ending = None
        s = self.open_set
        if s is None:
            return []
        s.vision_set = s.vision_counts = None
        return [SetVisionReset(s.id)] + ([self._record_start(s)] if e.mode != "off" else [])

    def _on_rejected(self, e: RepRejectedEvent, now: float) -> list:
        if self.session_id is None or not self._counting(e.exercise):
            return []
        if e.code in QUIET_REJECTIONS:
            return []
        # not activity for the 20-minute timeout (Decision 5: commands and counted reps are): last_activity stays
        self.notice = (f"Not counted: {e.reason}", now)
        return [Notice(self.notice[0])]

    def _on_recording(self, e: RecordingEvent) -> list:
        if e.status != "saved" or not e.file or e.t_start is None or e.t_end is None:
            level = logging.WARNING if e.status in ("error", "saved") else logging.INFO  # saved: but incomplete
            log.log(level, "vision's %s clip %s (part %d) was not stored: %s%s", e.camera, e.clip, e.part, e.status,
                    f" ({e.message})" if e.message else "")  # fmt: skip
            return []
        try:
            set_id = uuid.UUID(e.clip.rsplit("/", 1)[-1])
        except ValueError:
            return []
        return [RecordingSaved(set_id, e.camera, e.file, e.t_start, e.t_end, e.part)]

    # the view ------------------------------------------------------------------------------------------------

    def view(self, now: float) -> dict:
        """The live snapshot clients render (WS /live, GET /sessions/current). The service adds `vision` and
        `version`. `coaching` and `last_set` (form feedback) are newer than the clients of M3: they ignore them.
        `heart_rate` is the Watch's newest reading (clients hide it once it is 30 s old)."""
        heart = None if self.hr_latest is None else {"bpm": self.hr_latest.bpm, "at": iso(self.hr_latest.t)}
        b, s = self.block, self.open_set
        done = [] if b is None else self.today.get(b.exercise.slug, [])  # today's sets of this exercise, every block
        sets = [x.view(False) for x in done] + ([s.view(True)] if s is not None else [])
        nxt = None
        if b is not None and s is None:
            kg, source = self._next_weight()
            nxt = {"position": len(done) + 1, "weight_kg": kg, "weight_source": source}
        last = _past_view(self.last_session) if b is not None and self.last_session is not None else None
        earlier = [_past_view(x) for x in self.earlier_sessions] if b is not None and last is not None else []
        session = None
        if self.session_id is not None:
            session = {"id": str(self.session_id), "started_at": iso(self.started_t)}
        summary = None
        if b is not None and s is None and self.last_set is not None:
            x = self.last_set
            by_side = dict(x.by_side) if x.by_side is not None else None
            summary = last_set_summary(x.position, x.weight_kg, x.reps, by_side, x.judged, self._checks())
        return {
            "state": self.state,
            "server_time": iso(now),
            "session": session,
            "exercise": None if b is None else {**b.exercise.summary(), "block_id": str(b.id)},
            "sets": sets,
            "next": nxt,
            "last_session": last,
            "earlier_sessions": earlier,
            "rest_since": iso(self.rest_since) if s is None else None,
            "last_rep_t": self.last_rep_t,
            "notice": None if self.notice is None else {"text": self.notice[0], "at": iso(self.notice[1])},
            "coaching": None if b is None or b.coaching is None else b.coaching.view(),
            "last_set": summary,
            "heart_rate": heart,
        }


def _past_view(past: LastSession) -> dict:
    """An earlier session's sets of the exercise as the view shows them (`last_session`, `earlier_sessions`)."""
    sets = [
        {"position": p.position, "weight_kg": p.weight_kg, "reps": p.reps, "reps_by_side": p.reps_by_side,
         "distance_m": p.distance_m, "duration_s": p.duration_s}
        for p in past.sets
    ]  # fmt: skip
    return {"started_at": iso(past.started_t), "sets": sets}
