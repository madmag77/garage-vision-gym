"""The exercise catalogue. vision's exercises.yaml is the single source: slugs, names, which views, what a set
measures (`measure`: reps, metres or seconds), whether vision counts it at all (an entry without a `counter` is a
manual exercise), whether reps are counted per side (`sides: each`), the form checks it shows and judges (`checks`;
vision measures them) and how long vision waits without a rep before a set ends (`set_gap_seconds`, for the
backstop). core copies it into the `exercises` table at startup.

history_exercises.yaml (next to this module) adds the history-only exercises: imported from Hevy, known to core like
manual exercises, but left out of GET /exercises so no picker offers them (`ExerciseInfo.picker`)."""

from __future__ import annotations

import math
import re
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import NamedTuple

import yaml

SIDES = ("either", "each", "both")
MEASURES = ("reps", "distance", "time")  # what a set's number is: reps, metres or seconds

HISTORY_EXERCISES = Path(__file__).with_name("history_exercises.yaml")

CHECK_KEYS = frozenset({"label", "measure", "unit", "digits", "aim", "missed"})


class Unit(NamedTuple):
    """What a check's unit means to core: the decimals shown unless the check sets `digits`, and the numbers its aim
    may be, in the YAML or in a coaching record's targets (coaching.target_problems): the test, and how a message
    says it. One mapping, so a new unit cannot come without its range."""

    digits: int
    fits: Callable[[float], bool]
    allowed: str


UNITS = {
    "s": Unit(1, lambda v: v > 0, "more than 0 s"),
    "°": Unit(0, lambda v: 0 <= v <= 180, "0-180°"),
}
CHECK_NAME = re.compile(r"[a-z][a-z0-9_]*")
MAX_LABEL, MAX_MISSED = 20, 40


@dataclass(frozen=True)
class Check:
    """A form check as core shows and judges it (exercises.yaml `checks`; vision measures it and sends the value under
    `key`): the tile's label and unit, the decimals shown, the aim (at most or at least `target`; at it is on target)
    and the headline's phrase for a missed rep."""

    key: str
    label: str
    unit: str
    digits: int
    aim: str  # "max" | "min"
    target: float
    missed: str

    def with_target(self, target: float) -> Check:
        """The same check with a coaching record's number as its aim, in the YAML aim's direction."""
        return replace(self, target=float(target))

    def misses(self, value: float) -> bool:
        return value > self.target if self.aim == "max" else value < self.target


def _text(where: str, key: str, value, longest: int) -> str:
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > longest:
        raise ValueError(f"{where}: {key} must be text of 1-{longest} characters, got {value!r}")
    return value.strip()


def _checks(slug: str, raw) -> tuple[Check, ...]:
    """The exercise's `checks`, validated for what core uses, in YAML order; `measure` is vision's (it validates
    it), so a misspelt check stops both at start-up."""
    if raw is None:
        return ()
    if not isinstance(raw, dict):
        raise ValueError(f"{slug}.checks: expected a mapping of check name -> check, got {raw!r}")
    out = []
    for key, check in raw.items():
        where = f"{slug}.checks.{key}"
        if not isinstance(key, str) or not CHECK_NAME.fullmatch(key):
            raise ValueError(f"{where}: a check's name is snake_case (a-z, 0-9, _)")
        if not isinstance(check, dict):
            raise ValueError(f"{where}: expected a mapping, got {check!r}")
        unknown = sorted(map(str, set(check) - CHECK_KEYS))
        if unknown:
            raise ValueError(f"{where}: unknown key(s) {', '.join(unknown)}; allowed: {', '.join(sorted(CHECK_KEYS))}")
        missing = sorted(CHECK_KEYS - {"digits"} - set(check))
        if missing:
            raise ValueError(f"{where}: missing key(s) {', '.join(missing)}")
        unit = check["unit"]
        if not isinstance(unit, str) or unit not in UNITS:
            raise ValueError(f"{where}: unknown unit {unit!r}; expected one of {', '.join(UNITS)}")
        digits = check.get("digits", UNITS[unit].digits)
        if isinstance(digits, bool) or not isinstance(digits, int) or not 0 <= digits <= 3:
            raise ValueError(f"{where}: digits must be 0-3, got {digits!r}")
        aim = check["aim"]
        if not isinstance(aim, dict) or len(aim) != 1 or next(iter(aim)) not in ("max", "min"):
            raise ValueError(f"{where}: aim must be exactly one of max or min, e.g. {{max: 10}}, got {aim!r}")
        kind, target = next(iter(aim.items()))
        if isinstance(target, bool) or not isinstance(target, int | float) or not math.isfinite(target):
            raise ValueError(f"{where}: the aim's {kind} must be a number, got {target!r}")
        if not UNITS[unit].fits(target):  # as a coaching target must: the YAML cannot set what a record could not
            raise ValueError(f"{where}: the aim's {kind} must be {UNITS[unit].allowed}, got {target!r}")
        out.append(Check(key, _text(where, "label", check["label"], MAX_LABEL), unit, digits, kind, float(target),
                         _text(where, "missed", check["missed"], MAX_MISSED)))  # fmt: skip
    return tuple(out)


@dataclass(frozen=True)
class ExerciseInfo:
    slug: str
    name: str
    category: str = ""
    views: str | None = "3d"  # None: a manual exercise (no camera counting)
    sides: str = "either"
    config: dict = field(default_factory=dict, compare=False)
    set_gap_s: float | None = None  # vision ends its set after this long without a rep; None: Timing.set_gap_s
    checks: tuple[Check, ...] = field(default=(), compare=False)  # the form checks, in YAML order
    measure: str = "reps"  # reps | distance (metres) | time (seconds)
    counted: bool = True  # vision counts it (it has a counter); False: manual, its number typed in by the lifter
    picker: bool = True  # False: history-only (history_exercises.yaml), not offered by GET /exercises

    @property
    def per_side(self) -> bool:
        """Reps are counted per arm (L n / R m) within one set."""
        return self.sides == "each"

    def summary(self) -> dict:
        return {
            "slug": self.slug, "name": self.name, "category": self.category, "views": self.views,
            "per_side": self.per_side, "measure": self.measure, "manual": not self.counted,
        }  # fmt: skip


class _UniqueKeyLoader(yaml.SafeLoader):
    """safe_load, but a key given twice in one mapping is an error: safe_load silently keeps the last, so a second
    check or exercise of the same name would replace the first. A copy of vision's (core does not import vision)."""

    def construct_mapping(self, node, deep=False):
        seen = set()
        for key_node, _ in node.value:
            if key_node.tag == "tag:yaml.org,2002:merge":  # `<<` may repeat; SafeLoader flattens it
                continue
            key = self.construct_object(key_node, deep=deep)
            if key in seen:
                raise ValueError(f"exercises file: duplicate key {key!r} (line {key_node.start_mark.line + 1})")
            seen.add(key)
        return super().construct_mapping(node, deep)


def load_catalogue(path: str | Path, history: str | Path | None = HISTORY_EXERCISES) -> dict[str, ExerciseInfo]:
    """vision's exercises.yaml at `path`, then the history-only exercises (`history`; None: none). A slug in both is
    an error; a history-only exercise is a manual one (no counter)."""
    catalogue = _load(path, picker=True)
    if history is not None:
        extra = _load(history, picker=False)
        both = sorted(set(catalogue) & set(extra))
        if both:
            raise ValueError(f"{history}: {', '.join(both)} already in {path}: an exercise is in one file only")
        counted = sorted(slug for slug, ex in extra.items() if ex.counted)
        if counted:
            raise ValueError(f"{history}: {', '.join(counted)}: a history-only exercise has no counter")
        catalogue.update(extra)
    return catalogue


def _load(path: str | Path, picker: bool) -> dict[str, ExerciseInfo]:
    raw = yaml.load(Path(path).read_text(), Loader=_UniqueKeyLoader)
    entries = raw.get("exercises") if isinstance(raw, dict) else None
    if not isinstance(entries, dict) or not entries:
        raise ValueError(f"{path}: no exercises")
    catalogue = {}
    for slug, entry in entries.items():
        if not isinstance(entry, dict):
            raise ValueError(f"{path}: {slug}: expected a mapping (name, sides, ...), got {entry!r}")
        sides = entry.get("sides", "either")
        if sides not in SIDES:
            raise ValueError(f"{slug}: unknown sides {sides!r}; expected one of {', '.join(SIDES)}")
        gap = entry.get("set_gap_seconds")
        if gap is not None and (isinstance(gap, bool) or not isinstance(gap, int | float) or not gap > 0):
            raise ValueError(f"{slug}: set_gap_seconds must be a positive number of seconds, got {gap!r}")
        measure = entry.get("measure", "reps")
        if measure not in MEASURES:
            raise ValueError(f"{slug}: unknown measure {measure!r}; expected one of {', '.join(MEASURES)}")
        counted = "counter" in entry
        if counted and measure != "reps":
            raise ValueError(f"{slug}: a counted exercise (one with a counter) measures reps, not {measure!r}")
        catalogue[slug] = ExerciseInfo(
            slug=slug, name=entry["name"], category=entry.get("category", ""),
            views=entry.get("views", "3d") if counted else None, sides=sides, config=dict(entry),
            set_gap_s=None if gap is None else float(gap), checks=_checks(slug, entry.get("checks")), measure=measure,
            counted=counted, picker=picker,
        )  # fmt: skip
    return catalogue
