"""Exercise definitions loaded from YAML."""

from __future__ import annotations

from dataclasses import dataclass, fields
from importlib import resources
from pathlib import Path

import yaml

from gymvision.checks import CheckDef, parse_checks
from gymvision.counter import CounterConfig
from gymvision.signals import SIGNALS

CATEGORIES = ("barbell", "dumbbell", "bodyweight")
VIEWS = ("3d", "side_only")
MEASURES = ("reps", "distance", "time")
SIDES_OPTIONS = ("either", "each", "both")
DRIFT_JOINTS = ("wrist", "shoulder")


@dataclass(frozen=True)
class SmoothingConfig:
    min_cutoff: float = 1.5
    beta: float = 0.01


@dataclass(frozen=True)
class ExerciseConfig:
    slug: str
    name: str
    category: str
    signal: str
    views: str
    min_conf: float
    smoothing: SmoothingConfig
    counter: CounterConfig
    max_bar_drift: float | None = None  # torso lengths; None disables the check
    drift_joint: str = "wrist"  # the joint that carries the bar in a side view (see exercises.yaml)
    # degrees from vertical: a rep counts only when the median torso tilt over its frames is at least this (a rep at
    # exactly this tilt counts). None disables the check.
    # Judged from the side camera's 2D keypoints; a rep with no visible torso is kept.
    min_torso_tilt: float | None = None
    # degrees: a rep counts only when an arm's elbow angle, the median over the last moment before the rep's end (the
    # wrists reaching the top of a press), is at least this: the better arm of the two, each seen at min_conf (exactly
    # this counts). Judged from the side camera's 2D keypoints; no elbow seen keeps the rep. None disables the check.
    min_top_elbow_angle: float | None = None
    # torso lengths, the wrist above the shoulder (negative: below): a rep counts only when the higher hand's height,
    # the median over the rep's frames, is at least this (exactly this counts): a squat's hands hold the bar on the
    # back. Judged from the side camera's 2D keypoints; no wrist seen keeps the rep. None disables the check.
    min_wrist_height: float | None = None
    # either: count from one (causally chosen) side; each: per arm in one set (one-arm lifts); both: from both arms at
    # once, each movement once (lying lifts, whose far arm is hidden and reads short)
    sides: str = "either"
    # seconds without a rep before the live counter ends the set; None: LiveConfig.set_gap_seconds (8 s). Longer for
    # lifts reset between reps (deadlifts: up to 8.2 s on the floor between pulls).
    set_gap_seconds: float | None = None
    # the feet stay where they are during a rep (squat): live, an ankle a camera does not see well is taken where that
    # camera last saw it well (gymvision/live/feet.py)
    planted_feet: bool = False
    # form checks (exercises.yaml `checks`): measured on every counted rep and sent as RepCounted.metrics
    checks: tuple[CheckDef, ...] = ()


TOP_LEVEL_KEYS = frozenset({"defaults", "exercises"})
DEFAULTS_KEYS = frozenset({"min_conf", "smoothing", "max_bar_drift", "drift_joint"})
EXERCISE_KEYS = DEFAULTS_KEYS | {
    "name", "category", "signal", "views", "sides", "counter", "min_torso_tilt",
    "min_top_elbow_angle", "min_wrist_height", "set_gap_seconds", "planted_feet", "checks", "measure",
}  # fmt: skip
SMOOTHING_KEYS = frozenset(f.name for f in fields(SmoothingConfig))
COUNTER_KEYS = frozenset(f.name for f in fields(CounterConfig))
# a manual exercise (no counter): core lists it and the lifter types its number in; vision only validates it
MANUAL_KEYS = frozenset({"name", "category", "measure", "sides"})


def _check_keys(where: str, raw: dict, allowed: frozenset[str]) -> None:
    """A misspelled key would silently disable a rule, so unknown keys are an error."""
    if not isinstance(raw, dict):
        raise ValueError(f"{where}: expected a mapping, got {type(raw).__name__}")
    unknown = sorted(set(raw) - allowed)
    if unknown:
        raise ValueError(
            f"{where}: unknown key(s) {', '.join(map(str, unknown))}; allowed: {', '.join(sorted(allowed))}"
        )


class _UniqueKeyLoader(yaml.SafeLoader):
    """safe_load, but a key given twice in one mapping is an error: safe_load silently keeps the last, so a second
    check or exercise of the same name would replace the first."""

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


def load_exercises(path: str | Path | None = None) -> dict[str, ExerciseConfig]:
    if path is None:
        text = resources.files("gymvision").joinpath("exercises.yaml").read_text()
    else:
        text = Path(path).read_text()
    data = yaml.load(text, Loader=_UniqueKeyLoader)
    _check_keys("exercises file", data, TOP_LEVEL_KEYS)
    if "exercises" not in data:
        raise ValueError("exercises file: missing key exercises")
    defaults = data.get("defaults") or {}
    _check_keys("defaults", defaults, DEFAULTS_KEYS)
    _check_keys("defaults.smoothing", defaults.get("smoothing") or {}, SMOOTHING_KEYS)
    out = {}
    for slug, raw in data["exercises"].items():
        if isinstance(raw, dict) and "counter" not in raw:
            _check_manual(slug, raw)  # core's: vision counts nothing for it
            continue
        out[slug] = _parse(slug, raw, defaults)
    return out


def _check_manual(slug: str, raw: dict) -> None:
    """A manual exercise's entry: only what core needs, so a counted exercise that lost its counter fails loudly."""
    _check_keys(slug, raw, MANUAL_KEYS)
    for key in ("name", "category"):
        if key not in raw:
            raise ValueError(f"{slug}: missing key {key}")
    if raw["category"] not in CATEGORIES:
        raise ValueError(f"{slug}: unknown category {raw['category']!r}")
    if raw.get("measure", "reps") not in MEASURES:
        raise ValueError(f"{slug}: unknown measure {raw['measure']!r}; expected one of {', '.join(MEASURES)}")


def _parse(slug: str, raw: dict, defaults: dict) -> ExerciseConfig:
    _check_keys(slug, raw, EXERCISE_KEYS)
    _check_keys(f"{slug}.smoothing", raw.get("smoothing") or {}, SMOOTHING_KEYS)
    _check_keys(f"{slug}.counter", raw.get("counter"), COUNTER_KEYS)
    for key in ("name", "category", "signal", "views"):
        if key not in raw:
            raise ValueError(f"{slug}: missing key {key}")
    if raw["signal"] not in SIGNALS:
        raise ValueError(f"{slug}: unknown signal {raw['signal']!r}")
    if raw["category"] not in CATEGORIES:
        raise ValueError(f"{slug}: unknown category {raw['category']!r}")
    if raw["views"] not in VIEWS:
        raise ValueError(f"{slug}: unknown views {raw['views']!r}")
    if raw.get("measure", "reps") != "reps":
        raise ValueError(f"{slug}: a counted exercise (one with a counter) measures reps, not {raw['measure']!r}")
    drift_joint = raw.get("drift_joint", defaults.get("drift_joint", "wrist"))
    if drift_joint not in DRIFT_JOINTS:
        raise ValueError(f"{slug}: unknown drift_joint {drift_joint!r}; expected one of {', '.join(DRIFT_JOINTS)}")
    sides = raw.get("sides", "either")
    if sides not in SIDES_OPTIONS:
        raise ValueError(f"{slug}: unknown sides {sides!r}; expected one of {', '.join(SIDES_OPTIONS)}")
    try:
        smoothing = SmoothingConfig(**{**(defaults.get("smoothing") or {}), **(raw.get("smoothing") or {})})
        counter = CounterConfig(**raw["counter"])
    except (TypeError, ValueError) as e:
        raise ValueError(f"{slug}: {e}") from e
    tilt = raw.get("min_torso_tilt")
    if tilt is not None:
        if isinstance(tilt, bool) or not isinstance(tilt, int | float) or not 0 <= tilt < 90:
            raise ValueError(f"{slug}: min_torso_tilt must be a number of degrees, 0 <= x < 90, got {tilt!r}")
        tilt = float(tilt)
    elbow = raw.get("min_top_elbow_angle")
    if elbow is not None:
        if isinstance(elbow, bool) or not isinstance(elbow, int | float) or not 0 < elbow < 180:
            raise ValueError(f"{slug}: min_top_elbow_angle must be a number of degrees, 0 < x < 180, got {elbow!r}")
        elbow = float(elbow)
    hands = raw.get("min_wrist_height")
    if hands is not None:
        if isinstance(hands, bool) or not isinstance(hands, int | float) or not -2 <= hands <= 2:
            raise ValueError(f"{slug}: min_wrist_height must be a number of torso lengths, -2 <= x <= 2, got {hands!r}")
        hands = float(hands)
    gap = raw.get("set_gap_seconds")
    if gap is not None:
        if isinstance(gap, bool) or not isinstance(gap, int | float) or not gap > 0:
            raise ValueError(f"{slug}: set_gap_seconds must be a positive number of seconds, got {gap!r}")
        gap = float(gap)
    planted = raw.get("planted_feet", False)
    if not isinstance(planted, bool):
        raise ValueError(f"{slug}: planted_feet must be true or false, got {planted!r}")
    drift = raw.get("max_bar_drift", defaults.get("max_bar_drift"))
    return ExerciseConfig(
        slug=slug,
        name=raw["name"],
        category=raw["category"],
        signal=raw["signal"],
        views=raw["views"],
        min_conf=float(raw.get("min_conf", defaults.get("min_conf", 0.3))),
        smoothing=smoothing,
        counter=counter,
        max_bar_drift=None if drift is None else float(drift),
        drift_joint=drift_joint,
        min_torso_tilt=tilt,
        min_top_elbow_angle=elbow,
        min_wrist_height=hands,
        sides=sides,
        set_gap_seconds=gap,
        planted_feet=planted,
        checks=parse_checks(slug, raw.get("checks")),
    )
