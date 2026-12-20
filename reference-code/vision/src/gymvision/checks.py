"""Form checks, declared per exercise under `checks` in exercises.yaml
(docs/superpowers/specs/2026-11-24-form-checks-dsl-design.md).

A check names what to measure on each counted rep (`measure`) and how core shows and judges it (label, unit, digits,
aim, missed). Vision uses the measure and the digits; core uses the rest. Each side validates what it uses and both
refuse unknown keys, so a misspelt check fails at start-up instead of silently checking nothing.

A measure is one of four forms over a fixed vocabulary (measures.py evaluates them):
- {of: Q, at: M}                 Q at moment M
- {of: Q, over: P, take: T}      the max, min or median of Q over P, a phase or a pair of moments [M1, M2]; or its
                                 gain: how far Q went above where it started (its max minus its value at M1)
- {change: Q, from: M1, to: M2}  Q at M1 minus Q at M2
- {time_s: [M1, M2]}             seconds from M1 to M2
"""

from __future__ import annotations

import re
from dataclasses import dataclass

QUANTITIES = ("torso_tilt", "elbow_angle", "hip_angle", "knee_angle", "wrist_height", "shoulder_roll", "arm_angle")
# start, far, end: the counter's t_start, t_far, t_end. rest_peak: the counting signal's rest-side extreme just after
# t_end (a press's lockout; the rep's event waits for it). leave_far: the last frame near the far extreme before t_end.
# bar_off_floor, bar_at_knee: when the wrist (the bar) left its floor level before t_start, and when it was next as
# high as the knee (a deadlift's first pull). bar_on_floor: when it was back at the floor after t_end (a deadlift's
# landing; the rep's event waits for it). measures.py finds the bar moments in the keypoints.
MOMENTS = ("start", "far", "end", "rest_peak", "leave_far", "bar_off_floor", "bar_at_knee", "bar_on_floor")
# moments that come after the rep's end: the live counter holds the rep's event until they are known (or time out)
LATE_MOMENTS = frozenset({"rest_peak", "bar_on_floor"})
PHASES = {"rep": ("start", "end"), "out": ("start", "far"), "back": ("far", "end")}  # a name for a pair of moments
TAKES = ("max", "min", "median", "gain")
UNITS = {"s": 1, "°": 0}  # unit -> default digits
CHECK_KEYS = frozenset({"label", "measure", "unit", "digits", "aim", "missed"})
REQUIRED_KEYS = CHECK_KEYS - {"digits"}
KEY_RE = re.compile(r"[a-z][a-z0-9_]*")
FORMS = "{of, at}, {of, over, take}, {change, from, to}, {time_s}"


@dataclass(frozen=True)
class Measure:
    """One measurement in the fixed vocabulary of form checks; measures.py evaluates it."""

    kind: str  # "at" | "over" | "change" | "time_s"
    of: tuple[str, ...] = ()  # the quantity (at, over, change)
    moments: tuple[str, ...] = ()  # at: (M,); change, time_s: (M1, M2)
    span: tuple[str, str] | None = None  # over: the moments it runs between (a phase is resolved to its pair)
    take: str | None = None  # over

    @property
    def late_moments(self) -> frozenset[str]:
        """The moments after t_end it needs (LATE_MOMENTS): the rep's event waits for them (LiveCounter holds it)."""
        return LATE_MOMENTS.intersection(self.moments + (self.span or ()))


@dataclass(frozen=True)
class CheckDef:
    """What vision needs of a check: its name (the metric's key), what to measure and the decimals to send."""

    key: str
    measure: Measure
    digits: int


def _word(where: str, what: str, value, allowed) -> str:
    if value not in allowed:
        raise ValueError(f"{where}: unknown {what} {value!r}; expected one of {', '.join(allowed)}")
    return value


def _pair(where: str, what: str, value) -> list:
    if not isinstance(value, list) or len(value) != 2:
        raise ValueError(f"{where}: {what} takes a list of two, got {value!r}")
    return value


def _differ(where: str, form: str, what: str, a: str, b: str) -> tuple[str, str]:
    """A pair that names the same thing twice could only measure nothing (or zero), so it is refused."""
    if a == b:
        raise ValueError(f"{where}: {form} names the same {what} twice ({a!r})")
    return a, b


def parse_measure(where: str, raw) -> Measure:
    if not isinstance(raw, dict):
        raise ValueError(f"{where}: measure must be a mapping, got {raw!r}")
    keys = frozenset(raw)

    def q(value):
        return _word(where, "quantity", value, QUANTITIES)

    def m(value):
        return _word(where, "moment", value, MOMENTS)

    def span(value) -> tuple[str, str]:
        """`over`: a phase's name, or a list of two different moments."""
        if isinstance(value, list):
            a, b = _pair(where, "over", value)
            return _differ(where, "over", "moment", m(a), m(b))
        return PHASES[_word(where, "phase", value, tuple(PHASES))]

    if keys == {"of", "at"}:
        return Measure("at", (q(raw["of"]),), (m(raw["at"]),))
    if keys == {"of", "over", "take"}:
        return Measure("over", (q(raw["of"]),), span=span(raw["over"]), take=_word(where, "take", raw["take"], TAKES))
    if keys == {"change", "from", "to"}:
        return Measure("change", (q(raw["change"]),), _differ(where, "change", "moment", m(raw["from"]), m(raw["to"])))
    if keys == {"time_s"}:
        a, b = _pair(where, "time_s", raw["time_s"])
        return Measure("time_s", (), _differ(where, "time_s", "moment", m(a), m(b)))
    raise ValueError(f"{where}: measure {raw!r} is none of {FORMS}")


def parse_checks(slug: str, raw) -> tuple[CheckDef, ...]:
    """An exercise's `checks` (None: none). The presentation keys (label, aim, missed) are core's to validate."""
    if raw is None:
        return ()
    if not isinstance(raw, dict):
        raise ValueError(f"{slug}.checks: expected a mapping of check name -> check, got {raw!r}")
    out = []
    for key, check in raw.items():
        where = f"{slug}.checks.{key}"
        if not isinstance(key, str) or not KEY_RE.fullmatch(key):
            raise ValueError(f"{where}: a check's name is snake_case (a-z, 0-9, _), got {key!r}")
        if not isinstance(check, dict):
            raise ValueError(f"{where}: expected a mapping, got {check!r}")
        unknown = sorted(map(str, set(check) - CHECK_KEYS))
        if unknown:
            raise ValueError(f"{where}: unknown key(s) {', '.join(unknown)}; allowed: {', '.join(sorted(CHECK_KEYS))}")
        missing = sorted(REQUIRED_KEYS - set(check))
        if missing:
            raise ValueError(f"{where}: missing key(s) {', '.join(missing)}")
        unit = _word(where, "unit", check["unit"], tuple(UNITS))
        digits = check.get("digits", UNITS[unit])
        if isinstance(digits, bool) or not isinstance(digits, int) or not 0 <= digits <= 3:
            raise ValueError(f"{where}: digits must be 0-3, got {digits!r}")
        out.append(CheckDef(key, parse_measure(where, check["measure"]), digits))
    return tuple(out)
