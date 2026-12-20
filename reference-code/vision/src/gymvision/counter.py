"""Hysteresis rep counter: a rep is a rest -> far -> rest cycle of a 1-D signal."""

from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass
from typing import Literal

# A rep started from far starts at the bottom of its final rise, and its extreme is that bottom. A
# sample at or beyond rise_bottom_threshold (full_rom_threshold unless set) can always be that bottom. One
# between it and far_threshold only when it is within RISE_BOTTOM_TOLERANCE (a fraction of the rest-far band) of the
# lowest sample of the last RISE_WINDOW_SECONDS: otherwise a noise dip a third of the way up a slow
# (1-3 s) rise moved the start, and the extreme with it, past full_rom_threshold, and flagged a press
# from the rack partial. The window must cover that third of the rise; the tolerance must exceed the
# noise of a hold at the bottom (a high rack), so the start follows the end of the hold.
RISE_WINDOW_SECONDS = 1.0
RISE_BOTTOM_TOLERANCE = 0.1
# Why a cycle was not counted (Rejected.code, the rep_rejected event's code): the counter's own checks, then the bar
# drift check (count_reps, LiveCounter), the posture check (count_reps, LiveCounter: the torso, arms or hands were not
# where the exercise holds them), and the live counter's camera-did-not-see-it, lifter-at-the-image-edge and
# someone-at-the-camera checks.
REJECT_CODES = (
    "started_far",
    "too_short",
    "too_long",
    "return_not_seen",
    "short_phase",
    "bar_drift",
    "outside_image",
    "posture",
    "frame_edge",
    "too_close",
)


@dataclass(frozen=True)
class CounterConfig:
    rest_threshold: float
    far_threshold: float
    full_rom_threshold: float
    rest_side: Literal["high", "low"] = "high"
    min_rep_seconds: float = 0.4
    count_first_from_far: bool = False
    # Where a sample can always be the bottom a rep from far starts at (RISE_BOTTOM_TOLERANCE above); None:
    # full_rom_threshold. Set it deeper when full depth is judged leniently: the higher up a noisy sample may
    # restart a slow first press, the more of that press is cut off.
    rise_bottom_threshold: float | None = None
    min_phase_seconds: float = 0.0
    max_rep_seconds: float | None = None
    # Longest undetected stretch between the last sample at rest and the first one below rest over
    # which the rep is still timed from the last sample at rest. The existing case this keeps is a
    # descent hidden by a short dropout (0.9 s in the tests); real phases take >= ~0.50 s (golden
    # deadlift-05's pull). Past this the last rest sample is stale (the lifter stood undetected) and
    # adds the whole wait to the rep, so the rep is timed from the first sample below rest instead.
    # Erring long by up to 1 s is harmless against max_rep_seconds (8 s); erring short loses the
    # hidden descent.
    max_rest_gap_seconds: float = 1.0
    # Longest undetected stretch in a rep's return (from its extreme back to rest) over which the
    # rep is still counted. A rep is counted on its return to rest, so a return hidden for longer
    # was not seen: someone lost from view and seen again at rest is not a rep (golden deadlift-03:
    # a walk into the frame, then 4.5 s undetected; real reps' longest gap is 0.04 s). A shorter
    # gap, like a 0.9 s dropout during the lowering, is bridged, as for a hidden descent. Only a
    # stretch whose first sample afterwards is already on the rest side of far_threshold counts:
    # the return happened unseen. One that ends still at the far end (a dropout during a lockout
    # hold, the lowering then fully seen) hid no part of the return.
    max_return_gap_seconds: float = 1.0

    def __post_init__(self) -> None:
        if self.rest_side not in ("high", "low"):
            raise ValueError(f"rest_side must be 'high' or 'low', got {self.rest_side!r}")
        sign = 1.0 if self.rest_side == "high" else -1.0
        rest, far, full = (sign * x for x in (self.rest_threshold, self.far_threshold, self.full_rom_threshold))
        if not rest > far:
            raise ValueError("rest_threshold must lie on the rest side of far_threshold")
        if not full <= far:
            raise ValueError("full_rom_threshold must be at or beyond far_threshold")
        if self.rise_bottom_threshold is not None and not sign * self.rise_bottom_threshold <= full:
            raise ValueError("rise_bottom_threshold must be at or beyond full_rom_threshold")
        if self.min_rep_seconds < 0:
            raise ValueError("min_rep_seconds must be non-negative")
        if self.min_phase_seconds < 0:
            raise ValueError("min_phase_seconds must be non-negative")
        if not self.max_rest_gap_seconds > 0:
            raise ValueError("max_rest_gap_seconds must be positive")
        if not self.max_return_gap_seconds > 0:
            raise ValueError("max_return_gap_seconds must be positive")
        if self.max_rep_seconds is not None and self.max_rep_seconds <= self.min_rep_seconds:
            raise ValueError("max_rep_seconds must be greater than min_rep_seconds")


@dataclass(frozen=True)
class Rep:
    """A completed rest -> far -> rest cycle, full or partial.

    index is the counter's 1-based sequence number over everything it accepted, partial reps
    included. The pipeline drops some reps (bar drift) and renumbers the ones it keeps, so an index
    is not a rep count: UIs show CountResult.count, which counts full reps only.
    """

    index: int
    # t_start: the last sample at rest before the rep. If that sample is more than max_rest_gap_seconds
    # before the first sample below rest (a long undetected stretch), the first sample below rest. For a
    # rep started from far, the start of its final rise.
    t_start: float
    t_far: float  # time of the extreme; t_start <= t_far <= t_end
    t_end: float  # back at rest; the moment the rep is counted
    extreme: float  # most extreme signal value between t_start and t_end
    partial: bool  # extreme did not reach full_rom_threshold (from far: the final rise started short of it)


@dataclass(frozen=True)
class Rejected:
    """A rest -> far -> rest cycle that was not counted. code is stable (REJECT_CODES); reason is for people."""

    t_start: float
    t_end: float
    reason: str
    code: str


class RepCounter:
    """Causal rep counter for one stream of samples; feed it with update().

    State is per stream: there is no set reset. Offline (count_reps) one counter runs over one
    recording, usually one set. A live counter (M2) that runs across several sets will differ:

    - The from-far path (count_first_from_far: a first rep that starts at the far end, like a press
      from the rack) runs only in the initial "unknown" state, i.e. once per stream. In a live
      stream, the counter left rest when set 1 ended (the bar lowered from overhead), so set 2's
      first press goes through the normal rest path: it completes a cycle that started at the last
      sample at rest in set 1. Its window spans the rest between sets, so max_rep_seconds, when
      set, rejects it once that rest is longer (overhead_press sets none today: the rep counts, but
      its timing and extreme cover the whole rest). Offline, each recording gets its own counter,
      so this does not show. No golden exercise uses count_first_from_far yet (only
      overhead_press, untested on real recordings).
    - Live counting needs a set boundary that resets the counter to "unknown", or a from-far path
      that can run again after a long rest.
    """

    def __init__(self, config: CounterConfig) -> None:
        self.config = config
        self._sign = 1.0 if config.rest_side == "high" else -1.0
        self._rest = self._sign * config.rest_threshold
        self._far = self._sign * config.far_threshold
        self._full = self._sign * config.full_rom_threshold
        bottom = config.rise_bottom_threshold
        self._rise_bottom = self._full if bottom is None else self._sign * bottom
        self._bottom_tolerance = RISE_BOTTOM_TOLERANCE * (self._rest - self._far)
        self._window: deque[tuple[float, float]] = deque()  # (t, s), s increasing: sliding minimum
        self._phase = "unknown"
        self._t_start = 0.0
        self._t_last_rest = 0.0  # time of the latest sample at rest
        self._s_prev = math.inf  # previous valid sample, rest side positive
        self._t_prev = -math.inf  # time of the previous valid sample
        self._return_gap = 0.0  # longest undetected stretch since the extreme that ended past far_threshold
        self._t_far = 0.0
        self._extreme = math.inf
        self._from_far = False
        self._descent_seen = True  # False when the rep was first seen below rest after a long gap
        self._reps: list[Rep] = []
        self._rejected: list[Rejected] = []

    @property
    def reps(self) -> list[Rep]:
        return list(self._reps)

    @property
    def rejected(self) -> list[Rejected]:
        return list(self._rejected)

    @property
    def phase(self) -> str:
        return self._phase

    def cycle_too_long(self, t: float) -> bool:
        """The cycle in progress has run past max_rep_seconds by `t`, so it can only end rejected (too_long): no rep
        is in progress. Not a cycle from far, whose start moves to the bottom of its final rise (it is in "far" from
        the unknown state only; "moving" is always entered from rest)."""
        c = self.config
        in_cycle = self._phase == "moving" or (self._phase == "far" and not self._from_far)
        return c.max_rep_seconds is not None and in_cycle and t - self._t_start > c.max_rep_seconds

    def update(self, t: float, value: float) -> Rep | None:
        """Feed one sample; returns the Rep completed by this sample, if any."""
        if value is None or math.isnan(value):
            return None
        s = self._sign * value
        s_prev, self._s_prev = self._s_prev, s
        gap, self._t_prev = t - self._t_prev, t
        if self._phase == "unknown":
            if s >= self._rest:
                self._phase = "rest"
                self._t_last_rest = t
            elif s <= self._far:
                self._enter_far(t, s, t_start=t, from_far=True)
            return None
        if self._phase == "rest":
            if s >= self._rest:
                self._t_last_rest = t
            else:
                # The rep started after the last sample at rest. Measuring from here instead would
                # cut off a descent hidden by undetected (NaN) frames, unless that sample is stale.
                self._descent_seen = t - self._t_last_rest <= self.config.max_rest_gap_seconds
                self._t_start = self._t_last_rest if self._descent_seen else t
                if s <= self._far:
                    self._enter_far(t, s, t_start=self._t_start, from_far=False)
                else:
                    self._phase = "moving"
            return None
        if self._phase == "moving":
            if s >= self._rest:
                self._phase = "rest"
                self._t_last_rest = t
            elif s <= self._far:
                self._enter_far(t, s, t_start=self._t_start, from_far=False)
            return None
        # far phase
        if s < self._extreme:
            self._extreme = s
            self._t_far = t
            self._return_gap = 0.0
        elif s > self._far:
            # An undetected stretch hid the return only if the lifter was already on the way back when
            # seen again; one that ends still at the far end (a dropout during a lockout hold) did not.
            self._return_gap = max(self._return_gap, gap)
        at_bottom = self._from_far and (s <= self._recent_low(t, s) + self._bottom_tolerance or s <= self._rise_bottom)
        if at_bottom and s <= self._far and s <= s_prev:
            # A rep started from far is measured from the start of its final rise: the last sample
            # at the bottom of the far end that was not already rising. Measuring from the first
            # frame would include any wait (and an arm swing would pass min_rep_seconds); measuring
            # from the last sample <= far would cover only the far -> rest crossing, about a third of
            # a rise. Its extreme covers only that rise, not e.g. the arms hanging before the bar
            # was brought to the rack.
            self._t_start = t
            self._extreme = s
            self._t_far = t
            self._return_gap = 0.0
        if s >= self._rest:
            self._phase = "rest"
            self._t_last_rest = t
            return self._finish(t)
        return None

    def _enter_far(self, t: float, s: float, t_start: float, from_far: bool) -> None:
        self._phase = "far"
        self._t_start = t_start
        self._from_far = from_far
        self._extreme = s
        self._t_far = t
        self._return_gap = 0.0
        self._window.clear()
        if from_far:
            self._recent_low(t, s)

    def _recent_low(self, t: float, s: float) -> float:
        """Add a far-phase sample of a rep from far; the lowest s of the last RISE_WINDOW_SECONDS."""
        w = self._window
        while w and w[-1][1] >= s:
            w.pop()
        w.append((t, s))
        while w[0][0] < t - RISE_WINDOW_SECONDS:
            w.popleft()
        return w[0][1]

    def _reject_reason(self, t: float) -> tuple[str, str] | None:
        """(code, reason) when the cycle ending at t is not a rep."""
        c = self.config
        if self._from_far and not c.count_first_from_far:
            return "started_far", "started at the far end"
        duration = t - self._t_start
        # min_rep_seconds is for a full rest -> far -> rest cycle. A half-seen rep gets half the
        # minimum: one started from far is only its second half (far -> rest), and one whose descent
        # was hidden by a long rest gap is timed from the first sample below rest, often at the bottom.
        # A brisk 0.5 s press from the rack measures ~0.3-0.4 s here, an arm swing from the sides to
        # overhead ~0.2 s. Real returns take >= 0.79 s (golden), so no real rep is near either bound.
        half_seen = self._from_far or not self._descent_seen
        min_seconds = c.min_rep_seconds / 2 if half_seen else c.min_rep_seconds
        if duration < min_seconds:
            return "too_short", f"too short ({duration:.2f}s)"
        if c.max_rep_seconds is not None and duration > c.max_rep_seconds:
            return "too_long", f"too long ({duration:.1f}s)"
        if self._return_gap > c.max_return_gap_seconds:
            return "return_not_seen", f"return to rest not seen ({self._return_gap:.1f}s undetected)"
        if not self._from_far:
            # a descent hidden by a long gap is only partly seen and cannot be judged
            phases = [self._t_far - self._t_start] if self._descent_seen else []
            phase = min([*phases, t - self._t_far])
            if phase < c.min_phase_seconds:
                return "short_phase", f"a phase took only {phase:.2f}s"
        return None

    def _finish(self, t: float) -> Rep | None:
        rejected = self._reject_reason(t)
        if rejected is not None:
            code, reason = rejected
            self._rejected.append(Rejected(t_start=self._t_start, t_end=t, reason=reason, code=code))
            return None
        rep = Rep(
            index=len(self._reps) + 1,
            t_start=self._t_start,
            t_far=self._t_far,
            t_end=t,
            extreme=self._sign * self._extreme,
            partial=self._extreme > self._full,
        )
        self._reps.append(rep)
        return rep
