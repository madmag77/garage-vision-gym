"""Golden set: real recorded sets (as keypoint fixtures) with hand-counted reps."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import yaml

from gymvision.exercises import ExerciseConfig
from gymvision.keypoints import KeypointSequence
from gymvision.pipeline import count_reps

DEFAULT_MANIFEST = Path(__file__).resolve().parents[2] / "golden" / "manifest.yaml"
DUMBBELL_MIN_ACCURACY = 0.95


@dataclass(frozen=True)
class GoldenEntry:
    fixture: Path | None
    exercise: str
    reps: int
    notes: str = ""
    reps_per_side: dict[str, int] | None = None  # one-arm sets: hand counts of the arms given; reps is their sum
    arm_order: str | None = None  # with reps_per_side: "blocks" (row) or "alternating" (curls); None: not checked


@dataclass(frozen=True)
class GoldenResult:
    entry: GoldenEntry
    counted: int
    partial: int
    counted_per_side: dict[str, int] | None = None
    sets: int = 1  # sets the live counter split a per-side recording into (must be 1)

    @property
    def miscount(self) -> int:
        if self.entry.reps_per_side is None:
            return abs(self.counted - self.entry.reps)
        got = self.counted_per_side or {}
        return sum(abs(got.get(side, 0) - n) for side, n in self.entry.reps_per_side.items())

    @property
    def ok(self) -> bool:
        return self.miscount == 0 and self.sets == 1


SIDE_NAMES = ("left", "right")
ARM_ORDERS = ("blocks", "alternating")


def _entry(path: Path, item: dict) -> GoldenEntry:
    per_side = item.get("reps_per_side")
    if per_side is None:
        reps = int(item["reps"])
    else:
        if not isinstance(per_side, dict) or not per_side or set(per_side) - set(SIDE_NAMES):
            raise ValueError(f"{item.get('fixture')}: reps_per_side must map left and/or right to hand counts")
        per_side = {side: int(per_side[side]) for side in SIDE_NAMES if side in per_side}  # a side left out: unchecked
        reps = sum(per_side.values())
        if "reps" in item and int(item["reps"]) != reps:
            raise ValueError(f"{item.get('fixture')}: reps {item['reps']} != the sum of reps_per_side ({reps})")
    arm_order = item.get("arm_order")
    if arm_order is not None and (per_side is None or arm_order not in ARM_ORDERS):
        raise ValueError(f"{item.get('fixture')}: arm_order needs reps_per_side and is one of {', '.join(ARM_ORDERS)}")
    return GoldenEntry(
        fixture=(path.parent / item["fixture"]).resolve(),
        exercise=item["exercise"],
        reps=reps,
        notes=item.get("notes", ""),
        reps_per_side=per_side,
        arm_order=arm_order,
    )


def load_manifest(path: str | Path) -> list[GoldenEntry]:
    path = Path(path)
    data = yaml.safe_load(path.read_text()) or {}
    return [_entry(path, item) for item in data.get("sets") or []]


def count_per_side(seq: KeypointSequence, exercise: ExerciseConfig) -> tuple[dict[str, int], int, int, list[str]]:
    """Live counter over a recording: (full reps per arm, partial reps, sets used, arm of each full rep in order)."""
    from gymvision.live.counter import RepCounted, count_live

    by_side = dict.fromkeys(SIDE_NAMES, 0)
    partial, sets, order = 0, set(), []
    for e in count_live(seq, exercise):
        if not isinstance(e, RepCounted):
            continue
        sets.add(e.set_index)
        if e.side not in by_side:
            raise ValueError(
                f"{exercise.name}: a rep with no body side ({e.side!r}) at {e.t:.2f}s; reps are counted per arm only "
                "for an exercise with sides: each"
            )
        if e.rep.partial:
            partial += 1
        else:
            by_side[e.side] += 1
            order.append(e.side)
    return by_side, partial, len(sets), order


def evaluate(entries: list[GoldenEntry], exercises: dict[str, ExerciseConfig]) -> list[GoldenResult]:
    results = []
    for entry in entries:
        seq = KeypointSequence.load(entry.fixture)
        exercise = exercises[entry.exercise]
        if entry.reps_per_side is not None:
            by_side, partial, sets, _ = count_per_side(seq, exercise)
            results.append(GoldenResult(entry, sum(by_side.values()), partial, by_side, max(sets, 1)))
        else:
            result = count_reps(seq, exercise)
            results.append(GoldenResult(entry=entry, counted=result.count, partial=result.partial_count))
    return results


def accuracy(results: list[GoldenResult]) -> float:
    """1 - total miscount / total expected reps. With nothing expected, any counted rep is a miss."""
    expected = sum(r.entry.reps for r in results)
    if expected == 0:
        return 1.0 if all(r.counted == 0 for r in results) else 0.0
    return 1.0 - sum(r.miscount for r in results) / expected


def passes_targets(results: list[GoldenResult], exercises: dict[str, ExerciseConfig]) -> bool:
    """Barbell sets counted exactly and dumbbell accuracy >= DUMBBELL_MIN_ACCURACY.

    No results at all do not pass. A category with no sets has nothing to judge and does not fail.
    """
    if not results:
        return False
    barbell = [r for r in results if exercises[r.entry.exercise].category == "barbell"]
    dumbbell = [r for r in results if exercises[r.entry.exercise].category == "dumbbell"]
    return all(r.ok for r in barbell) and accuracy(dumbbell) >= DUMBBELL_MIN_ACCURACY - 1e-9
