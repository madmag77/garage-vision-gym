"""Coaching: an exercise's cues and the numbers that override its form checks' aims (the form-feedback spec,
docs/superpowers/specs/2026-11-23-…, and the form-checks spec, 2026-11-24-form-checks-dsl-design.md).

They live in the `coaching` table, one append-only row per change, the newest current (coaching_store.py). This module
holds what needs no database: the validation of a new version (PUT /coaching/{slug}, `gymcore coaching set`), the
judging of each rep by the exercise's form checks (exercises.yaml `checks`, with a record's numbers in place of their
aims), and the summary of a closed set the dashboard and the phone show."""

from __future__ import annotations

import math
import statistics
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, Strict, StringConstraints, field_validator

from gymcore.exercises import UNITS, Check

MAX_CUES = 4
MAX_CUE_CHARS = 60

Cue = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_CUE_CHARS)]

Number = Annotated[float, Strict()]  # an int passes; a bool or a number string does not

MAX_NOTE_CHARS = 500


class CoachingIn(BaseModel):
    """A new version of an exercise's coaching: PUT /coaching/{slug}'s body and `gymcore coaching set`'s stdin."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    cues: list[Cue] = Field(max_length=MAX_CUES)
    # check name -> the number that replaces its aim (exercises.yaml); the names are checked against the exercise's
    # checks by the API and the CLI
    targets: dict[Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]*$")], Number] = Field(default_factory=dict)
    source: Literal["manual", "analysis"] = "manual"  # analysis: M5's after-workout analysis wrote it
    note: str | None = Field(None, max_length=MAX_NOTE_CHARS)  # why it changed, e.g. "form review of 2026-11-23, set 3"

    @field_validator("note", mode="before")
    @classmethod
    def _trim_note(cls, value):
        """Trimmed; an empty note is no note."""
        return (value.strip() or None) if isinstance(value, str) else value

    def targets_dict(self) -> dict[str, float]:
        """The targets as stored: check name -> number."""
        return dict(self.targets)


@dataclass(frozen=True)
class Coaching:
    """An exercise's current cues and targets (check name -> the number in place of its aim), as the workout keeps them
    on its block. They are read when the exercise is chosen, so a change applies from the next selection. A stored
    target that is not a check (an old record's min_lower_s) is kept here as stored and judges nothing: see `aims`."""

    cues: tuple[str, ...] = ()
    targets: dict[str, float] = field(default_factory=dict)

    def view(self) -> dict:
        """The live view's `coaching`."""
        return {"cues": list(self.cues), "targets": dict(self.targets)}


def _number(value: Any) -> float | None:
    """A metric vision sent, if it is a finite number (vision may add metrics of other kinds: they are not core's)."""
    if isinstance(value, bool) or not isinstance(value, int | float) or not math.isfinite(value):
        return None
    return float(value)


def _round_half_away(value: float, ndigits: int) -> float:
    """Round half away from zero (1.25 -> 1.3, -2.5 -> -3), on the number's shortest decimal form: Python's round()
    is banker's rounding on the binary value, so the same number would show differently on another screen."""
    step = Decimal(1).scaleb(-ndigits)
    return float(Decimal(repr(value)).quantize(step, rounding=ROUND_HALF_UP))


def _reps(k: int, n: int) -> str:
    if k == n:
        if n == 2:
            return "both reps"
        if n > 2:
            return f"all {n} reps"
    return "1 rep" if k == 1 else f"{k} of {n} reps"


def unknown_targets(checks: tuple[Check, ...], targets: dict) -> list[str]:
    """The target names that are not checks of the exercise."""
    known = {c.key for c in checks}
    return sorted(k for k in targets if k not in known)


def _shown(value: float) -> str:
    return str(int(value)) if float(value).is_integer() else str(value)


def target_problems(slug: str, checks: tuple[Check, ...], targets: dict) -> str | None:
    """What is wrong with a new version's targets, in one message, or None: a name that is not a check of the
    exercise (a misspelt one would silently judge nothing), and a number outside its check's range (a time must be
    more than 0 s, an angle 0-180°). PUT /coaching/{slug} answers it with 422 and `gymcore coaching set` prints it
    and exits 2, so both say the same. Only a write is checked: a stored record is used as it is (see `aims`)."""
    problems = []
    if stale := unknown_targets(checks, targets):
        known = ", ".join(c.key for c in checks) or "none"
        problems.append(f"{slug} has no check(s) {', '.join(stale)}; its checks: {known}")
    for c in checks:
        if c.key not in targets:
            continue
        unit = UNITS[c.unit]  # the range a YAML aim of this unit is held to as well
        if not unit.fits(targets[c.key]):
            problems.append(f"{slug}: {c.key} must be {unit.allowed}, got {_shown(targets[c.key])}")
    return ". ".join(problems) or None


def aims(checks: tuple[Check, ...], targets: dict) -> tuple[Check, ...]:
    """The exercise's checks with a coaching record's numbers in place of their YAML aims (same direction). A target
    that is not a check (an old record's min_lower_s) is ignored; the workout logs it when it takes the record, on
    selection and on restore."""
    return tuple(c.with_target(targets[c.key]) if _number(targets.get(c.key)) is not None else c for c in checks)


def judge_rep(checks: tuple[Check, ...], vision: dict) -> dict:
    """A rep's stored metrics: vision's value for each check (None if it sent none, or not a finite number) and
    `form`, the keys of the checks it missed, in YAML order. At the aim is on target; a check without a value is not
    judged. Anything else vision sent is not kept."""
    values = {c.key: _number(vision.get(c.key)) for c in checks}
    return {**values, "form": [c.key for c in checks if values[c.key] is not None and c.misses(values[c.key])]}


def _join(words: list[str], last: str) -> str:
    """Words in a list: one word, "a and b", or "a, b and c" (`last`: "and" or "or")."""
    return words[0] if len(words) == 1 else f"{', '.join(words[:-1])} {last} {words[-1]}"


def headline(n: int, checks: tuple[Check, ...], entries: list[dict]) -> str:
    """The last set in plain sentences, built here so the dashboard and the phone say the same thing: each missed
    check's phrase in YAML order, the first "on k of n reps" (or all n, both, 1 rep), the others "on k" ("on 1 rep"
    in a one-rep set); otherwise a good set naming the checks that measured something, or no reading. Each phrase
    starts its own sentence, so it keeps its capital. n: the set's full reps; entries: last_set_summary's, with
    `missed` and `measured`."""
    said = []
    for c, e in zip(checks, entries, strict=True):
        k = e["missed"]
        if not k:
            continue
        if not said:
            said.append(f"{c.missed} on {_reps(k, n)}.")
        else:
            short = "1 rep" if n == 1 else "both" if k == n == 2 else f"all {n}" if k == n and n > 2 else str(k)
            said.append(f"{c.missed} on {short}.")
    if said:
        return " ".join(said)
    seen = [c.label.lower() for c, e in zip(checks, entries, strict=True) if e["measured"]]
    if not seen:
        return f"No {_join([c.label.lower() for c in checks], 'or')} reading for this set."
    return f"Good set: {_join(seen, 'and')} on target."


def last_set_summary(position: int, weight_kg: float | None, reps: int, reps_by_side: dict | None,
                     judged: list[dict], checks: tuple[Check, ...]) -> dict | None:  # fmt: skip
    """The live view's `last_set` (form-checks spec §6): per check, in YAML order, the median over the set's full
    reps (`judged`: their stored metrics, in the set's order) rounded to its digits, the aim, how many reps missed it
    of how many were measured, and `worst`: the missed rep furthest from the aim as {"rep": its 1-based place among
    the full reps, "value": rounded like the median} (the earlier on a tie), None with nothing missed. A median can
    meet the aim while a rep missed it, so the tile names that rep. The counts use the stored values against these
    aims, not the stored `form`: after a restart or a new record the aims may differ. A rep stored before the checks
    (lower_s, torso_rise_deg) has no value for any of them. good: nothing missed and something measured. None for an
    exercise without checks."""
    if not checks:
        return None
    entries = []
    for c in checks:
        placed = [(i, v) for i, v in enumerate((_number(m.get(c.key)) for m in judged), 1) if v is not None]
        seen = [v for _, v in placed]
        value = _round_half_away(statistics.median(seen), c.digits) if seen else None
        misses = [(i, v) for i, v in placed if c.misses(v)]
        worst = None
        if misses:
            rep, far = max(misses, key=lambda p: (abs(p[1] - c.target), -p[0]))  # the earlier rep on a tie
            worst = {"rep": rep, "value": _round_half_away(far, c.digits)}
        entries.append({
            "key": c.key, "label": c.label, "unit": c.unit, "digits": c.digits, "value": value,
            "aim": {c.aim: c.target}, "missed": len(misses), "measured": len(seen), "worst": worst,
        })  # fmt: skip
    good = not any(e["missed"] for e in entries) and any(e["measured"] for e in entries)
    return {
        "position": position, "weight_kg": weight_kg, "reps": reps, "reps_by_side": reps_by_side, "checks": entries,
        "good": good, "headline": headline(len(judged), checks, entries),
    }  # fmt: skip
