from pathlib import Path

import pytest

from gymvision.exercises import SmoothingConfig, load_exercises

EXPECTED = {
    "squat",
    "deadlift",
    "romanian_deadlift",
    "bench_press",
    "overhead_press",
    "dumbbell_row",
    "chest_fly",
    "curl",
}


def test_bundled_exercises_load():
    assert set(load_exercises()) == EXPECTED


def test_categories():
    barbell = {slug for slug, ex in load_exercises().items() if ex.category == "barbell"}
    assert barbell == {"squat", "deadlift", "romanian_deadlift", "bench_press", "overhead_press"}


def test_deadlift_counts_when_the_bar_returns_to_the_floor():
    ex = load_exercises()["deadlift"]
    assert ex.signal == "hip_angle"
    assert ex.counter.rest_side == "low"


def test_presses_use_wrist_height():
    ex = load_exercises()
    assert ex["bench_press"].signal == "wrist_height"
    assert ex["overhead_press"].signal == "wrist_height"


def test_poc_rejection_rules_for_squat_and_deadlift():
    ex = load_exercises()
    for slug in ("squat", "deadlift"):
        assert ex[slug].max_bar_drift is not None
        assert ex[slug].counter.max_rep_seconds is not None
        assert ex[slug].counter.min_phase_seconds > 0
    assert ex["curl"].max_bar_drift is None


def test_bar_drift_limit_loads_from_max_bar_drift(tmp_path):
    path = tmp_path / "ex.yaml"
    path.write_text(YAML.replace("    views: 3d\n", "    views: 3d\n    max_bar_drift: 0.3\n", 1))
    assert load_exercises(path)["squat"].max_bar_drift == 0.3


def test_bar_drift_is_tracked_where_the_bar_is():
    ex = load_exercises()
    assert ex["squat"].drift_joint == "shoulder"  # bar on the back
    assert ex["deadlift"].drift_joint == "wrist"  # bar in the hands


YAML = """
defaults:
  min_conf: 0.4
  smoothing: {min_cutoff: 2.0, beta: 0.1}
exercises:
  squat:
    name: Squat
    category: barbell
    signal: knee_angle
    views: 3d
    smoothing: {beta: 0.5}
    counter: {rest_threshold: 160, far_threshold: 120, full_rom_threshold: 95}
"""


def test_overrides_merge_with_defaults(tmp_path):
    path = tmp_path / "ex.yaml"
    path.write_text(YAML)
    ex = load_exercises(path)["squat"]
    assert ex.smoothing == SmoothingConfig(min_cutoff=2.0, beta=0.5)
    assert ex.min_conf == 0.4
    assert ex.counter.min_rep_seconds == 0.4  # CounterConfig default
    assert ex.max_bar_drift is None
    assert ex.drift_joint == "wrist"


@pytest.mark.parametrize(
    "bad",
    [
        ("signal: knee_angle", "signal: nose_angle"),
        ("category: barbell", "category: kettlebell"),
        ("views: 3d", "views: 4d"),
        ("views: 3d", "views: 3d\n    drift_joint: elbow"),
    ],
)
def test_invalid_values_are_rejected(tmp_path, bad):
    path = tmp_path / "ex.yaml"
    path.write_text(YAML.replace(*bad))
    with pytest.raises(ValueError):
        load_exercises(path)


@pytest.mark.parametrize(
    "old, new, match",
    [
        ("defaults:", "default:", r"unknown key\(s\) default;"),
        ("  min_conf: 0.4", "  min_cnof: 0.4", "min_cnof"),
        ("    views: 3d\n", "    views: 3d\n    max_bar_drfit: 0.3\n", "squat.*max_bar_drfit"),
        ("    views: 3d\n", "    views: 3d\n    min_phase_seconds: 0.3\n", "squat.*min_phase_seconds"),
        ("    views: 3d\n", "    views: 3d\n    max_hand_drift: 0.3\n", "squat.*max_hand_drift"),
        ("  min_conf: 0.4", "  min_conf: 0.4\n  max_hand_drift: 0.3", "defaults.*max_hand_drift"),
        ("smoothing: {beta: 0.5}", "smoothing: {betta: 0.5}", "squat.*betta"),
        ("full_rom_threshold: 95}", "full_rom_threshold: 95, min_phase_second: 0.3}", "squat.*min_phase_second"),
    ],
    ids=[
        "top-level",
        "defaults",
        "exercise",
        "counter-key-at-exercise-level",
        "renamed-max_hand_drift",
        "renamed-max_hand_drift-in-defaults",
        "smoothing",
        "counter",
    ],
)
def test_unknown_keys_are_rejected(tmp_path, old, new, match):
    path = tmp_path / "ex.yaml"
    assert old in YAML
    path.write_text(YAML.replace(old, new, 1))
    with pytest.raises(ValueError, match=match):
        load_exercises(path)


def test_missing_counter_key_is_a_value_error(tmp_path):
    path = tmp_path / "ex.yaml"
    path.write_text(YAML.replace("rest_threshold: 160, ", ""))
    with pytest.raises(ValueError, match="squat"):
        load_exercises(path)


def test_rows_and_the_bench_need_a_torso_tilt():
    """Rows are done bent over (30), the bench lying down (80: sitting up after racking the bar is not a press)."""
    ex = load_exercises()
    assert {slug: e.min_torso_tilt for slug, e in ex.items() if e.min_torso_tilt is not None} == {
        "dumbbell_row": 30.0, "bench_press": 80.0,
    }  # fmt: skip


def test_min_torso_tilt_loads_from_yaml(tmp_path):
    path = tmp_path / "ex.yaml"
    path.write_text(YAML.replace("    views: 3d\n", "    views: 3d\n    min_torso_tilt: 25\n", 1))
    assert load_exercises(path)["squat"].min_torso_tilt == 25.0
    path.write_text(YAML)
    assert load_exercises(path)["squat"].min_torso_tilt is None


@pytest.mark.parametrize("bad", [-1, 90, 120, "steep"])
def test_min_torso_tilt_must_be_from_0_up_to_90(tmp_path, bad):
    path = tmp_path / "ex.yaml"
    path.write_text(YAML.replace("    views: 3d\n", f"    views: 3d\n    min_torso_tilt: {bad}\n", 1))
    with pytest.raises(ValueError, match="min_torso_tilt"):
        load_exercises(path)


def test_eccentric_is_gone(tmp_path):
    # The lowering is a time_s form check now; the old key is refused like any misspelling.
    path = tmp_path / "ex.yaml"
    path.write_text(YAML.replace("    views: 3d\n", "    views: 3d\n    eccentric: out\n", 1))
    with pytest.raises(ValueError, match="unknown key"):
        load_exercises(path)


@pytest.mark.parametrize("bad", ["0", "-3", "'15'", "true"])
def test_set_gap_seconds_must_be_a_positive_number(tmp_path, bad):
    path = tmp_path / "ex.yaml"
    path.write_text(YAML.replace("    views: 3d\n", f"    views: 3d\n    set_gap_seconds: {bad}\n", 1))
    with pytest.raises(ValueError, match="set_gap_seconds"):
        load_exercises(path)


def test_manual_exercises_are_checked_and_skipped(tmp_path):
    """An entry without a counter is a manual exercise: core shows it and the lifter types its number in; vision
    counts nothing for it, so it is not among vision's exercises (and `active` with it is an unknown exercise)."""
    raw = (Path(__file__).parents[1] / "src/gymvision/exercises.yaml").read_text()
    for slug in ("farmers_walk", "dead_bug", "dragon_flag", "side_plank", "pullup"):
        assert f"\n  {slug}:" in raw
    assert set(load_exercises()) == EXPECTED
    ok = tmp_path / "ok.yaml"
    ok.write_text("exercises:\n  walk: {name: Walk, category: bodyweight, measure: distance}\n")
    assert load_exercises(ok) == {}


@pytest.mark.parametrize(
    ("entry", "match"),
    [
        ("{name: Walk, category: bodyweight, measure: kg}", "measure"),
        ("{name: Walk, category: kettlebell}", "category"),
        ("{category: bodyweight}", "name"),
        ("{name: Walk, category: bodyweight, signal: knee_angle}", "unknown key"),
    ],
)
def test_bad_manual_exercises_are_rejected(tmp_path, entry, match):
    bad = tmp_path / "bad.yaml"
    bad.write_text(f"exercises:\n  walk: {entry}\n")
    with pytest.raises(ValueError, match=match):
        load_exercises(bad)


def test_a_counted_exercise_measures_reps(tmp_path):
    text = (Path(__file__).parents[1] / "src/gymvision/exercises.yaml").read_text()
    bad = tmp_path / "bad.yaml"
    bad.write_text(text.replace("    signal: knee_angle\n", "    signal: knee_angle\n    measure: time\n", 1))
    with pytest.raises(ValueError, match="measures reps"):
        load_exercises(bad)
