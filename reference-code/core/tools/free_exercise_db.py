#!/usr/bin/env python3
"""Write src/gymcore/exercise_guides.json: each exercise's muscles and how-to steps, from Free Exercise DB
(https://github.com/yuhonas/free-exercise-db, data under the Unlicense; its pictures are not used).

    core/tools/free_exercise_db.py            # fetch the pinned commit and write the file

Spec: docs/superpowers/specs/2026-12-20-muscle-sets-design.md. Run it after adding an exercise (and a line below)."""

from __future__ import annotations

import json
import re
import urllib.request
from pathlib import Path

COMMIT = "a304abf2afcf2d2e89db658431f2a1ae52b5ebf1"
URL = f"https://raw.githubusercontent.com/yuhonas/free-exercise-db/{COMMIT}/dist/exercises.json"
OUT = Path(__file__).resolve().parents[1] / "src" / "gymcore" / "exercise_guides.json"

# our slug -> its name there: muscles and steps
SAME = {
    "squat": "Barbell Squat",
    "deadlift": "Barbell Deadlift",
    "romanian_deadlift": "Romanian Deadlift",
    "bench_press": "Barbell Bench Press - Medium Grip",
    "overhead_press": "Standing Military Press",
    "dumbbell_row": "One-Arm Dumbbell Row",
    "chest_fly": "Dumbbell Flyes",
    "curl": "Dumbbell Bicep Curl",
    "farmers_walk": "Farmer's Walk",
    "dead_bug": "Dead Bug",
    "side_plank": "Side Bridge",
    "pullup": "Pullups",
    "single_leg_rdl": "Kettlebell One-Legged Deadlift",
    "leg_press": "Leg Press",
    "dip": "Parallel Bar Dip",
    "plank": "Plank",
    "bulgarian_split_squat": "Split Squat with Dumbbells",
    "dumbbell_overhead_press": "Standing Dumbbell Press",
    "dumbbell_shoulder_press": "Dumbbell Shoulder Press",
    "rack_pull": "Rack Pulls",
    "landmine_180": "Landmine 180's",
    "lateral_raise": "Side Lateral Raise",
    "dumbbell_bent_over_row": "Bent Over Two-Dumbbell Row",
    "dumbbell_floor_press": "Dumbbell Floor Press",
    "dumbbell_bench_press": "Dumbbell Bench Press",
    "barbell_bent_over_row": "Bent Over Barbell Row",
    "bodyweight_squat": "Bodyweight Squat",
}
# the same muscles, but its steps are for another variation
MUSCLES_ONLY = {
    "single_arm_landmine_press": "Single-Arm Linear Jammer",
    "single_leg_calf_raise": "Standing Dumbbell Calf Raise",
    "hanging_knee_raise": "Alternating Hanging Knee Raises",
}
# not there: (main, helping), ours
OURS = {
    "dragon_flag": (["abdominals"], []),
    "hollow_rock": (["abdominals"], []),
    "landmine_squat_and_press": (["quadriceps", "shoulders"], ["glutes", "triceps"]),
    "lateral_lunge": (["quadriceps"], ["adductors", "glutes", "hamstrings"]),
    "crow_gravity_bars": (["shoulders"], ["abdominals", "triceps"]),
}
NOT_COUNTED = ("rowing_machine", "cycling", "warm_up")

BOILERPLATE = re.compile(r"(Repeat|Perform) (the|this|for)\b.*\b(repetitions|times|program)\.")
KNEES_PAST_TOES = re.compile(r" Tip: If you performed the exercise correctly, the front of the knees .*$")
NOTE_ON_A_MISSING_SECTION = re.compile(r" \(Note: For the purposes of this discussion .*?\)\.")


def steps(entry: dict) -> list[str]:
    out = []
    for step in entry["instructions"]:
        step = NOTE_ON_A_MISSING_SECTION.sub("", KNEES_PAST_TOES.sub("", step)).strip()
        if step and not BOILERPLATE.fullmatch(step):
            out.append(step)
    return out


def main() -> None:
    with urllib.request.urlopen(URL, timeout=60) as answer:
        db = {e["name"]: e for e in json.load(answer)}
    out = {}
    for slug, name in {**SAME, **MUSCLES_ONLY}.items():
        entry = db[name]
        out[slug] = {"primary": entry["primaryMuscles"], "secondary": entry["secondaryMuscles"],
                     "guide": steps(entry) if slug in SAME else []}  # fmt: skip
    for slug, (primary, secondary) in OURS.items():
        out[slug] = {"primary": primary, "secondary": secondary, "guide": []}
    for slug in NOT_COUNTED:
        out[slug] = {"primary": [], "secondary": [], "guide": []}
    head = {"source": "https://github.com/yuhonas/free-exercise-db", "commit": COMMIT, "license": "Unlicense",
            "written_by": "core/tools/free_exercise_db.py"}  # fmt: skip
    OUT.write_text(json.dumps({**head, "exercises": dict(sorted(out.items()))}, indent=1, ensure_ascii=False) + "\n")
    print(f"{OUT.name}: {len(out)} exercises, {sum(bool(e['guide']) for e in out.values())} with a guide")


if __name__ == "__main__":
    main()
