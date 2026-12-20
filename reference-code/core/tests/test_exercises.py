import pytest

from gymcore.config import DEFAULT_EXERCISES
from gymcore.exercises import HISTORY_EXERCISES, UNITS, Check, load_catalogue


def test_the_catalogue_is_vision_exercises_yaml():
    cat = load_catalogue(DEFAULT_EXERCISES)
    assert list(cat)[:2] == ["squat", "deadlift"]
    assert {"romanian_deadlift", "bench_press", "overhead_press", "dumbbell_row", "curl"} <= set(cat)
    squat = cat["squat"]
    assert squat.name == "Squat" and squat.views == "3d" and squat.sides == "either" and not squat.per_side
    bench = cat["bench_press"]
    assert bench.sides == "both" and not bench.per_side  # counted from both arms, one count (not L n / R n)
    assert squat.config["signal"] == "knee_angle"
    assert cat["bench_press"].views == "side_only"


def test_rows_and_alternating_curls_are_counted_per_side():
    cat = load_catalogue(DEFAULT_EXERCISES)
    assert {slug for slug, ex in cat.items() if ex.per_side and ex.picker} == {"dumbbell_row", "curl"}


def test_summary_is_what_clients_see():
    ex = load_catalogue(DEFAULT_EXERCISES)["dumbbell_row"]
    assert ex.summary() == {
        "slug": "dumbbell_row", "name": "Dumbbell row", "category": "dumbbell", "views": "3d", "per_side": True,
        "measure": "reps", "manual": False,
    }  # fmt: skip


def test_manual_exercises_have_a_measure_and_no_views():
    cat = load_catalogue(DEFAULT_EXERCISES)
    manual = {slug: ex.measure for slug, ex in cat.items() if not ex.counted and ex.picker}
    assert manual == {"farmers_walk": "distance", "dead_bug": "reps", "dragon_flag": "reps", "side_plank": "time",
                      "pullup": "reps"}  # fmt: skip
    walk = cat["farmers_walk"]
    assert walk.name == "Farmer's walk" and walk.views is None and walk.category == "dumbbell"
    assert walk.summary()["manual"] is True and walk.summary()["measure"] == "distance"
    assert all(ex.measure == "reps" for ex in cat.values() if ex.counted)


def test_a_bad_measure_is_rejected(tmp_path):
    bad = tmp_path / "bad.yaml"
    bad.write_text("exercises:\n  x: {name: X, category: bodyweight, measure: kg}\n")
    with pytest.raises(ValueError, match="measure"):
        load_catalogue(bad)
    counted = tmp_path / "counted.yaml"
    counted.write_text("exercises:\n  x: {name: X, measure: time, counter: {rest_threshold: 1}}\n")
    with pytest.raises(ValueError, match="measures reps"):
        load_catalogue(counted)


def test_bad_files_are_rejected(tmp_path):
    empty = tmp_path / "empty.yaml"
    empty.write_text("defaults: {}\n")
    with pytest.raises(ValueError, match="no exercises"):
        load_catalogue(empty)
    bad = tmp_path / "bad.yaml"
    bad.write_text("exercises:\n  x: {name: X, views: 3d, sides: all}\n")
    with pytest.raises(ValueError, match="sides"):
        load_catalogue(bad)


def test_an_empty_entry_is_a_clear_error(tmp_path):
    null = tmp_path / "null.yaml"
    null.write_text("exercises:\n  squat: {name: Squat}\n  lunge:\n")  # an entry left half-written
    with pytest.raises(ValueError, match="lunge: expected a mapping"):
        load_catalogue(null)


def test_the_repo_catalogue_has_the_form_checks():
    cat = load_catalogue(DEFAULT_EXERCISES)
    assert [c.key for c in cat["dumbbell_row"].checks] == ["lowering", "twist"]
    lean_back = Check("lean_back", "Lean back", "°", 0, "max", 12.0, "Leaned back")
    lockout = Check("lockout", "Lockout", "°", 0, "min", 135.0, "Elbows short of lockout")
    assert cat["overhead_press"].checks == (lean_back, lockout)
    assert cat["deadlift"].checks[0] == Check("hips_first", "Hips first", "°", 0, "max", 5.0, "Hips rose first")
    assert cat["deadlift"].checks[1].digits == 1 and cat["romanian_deadlift"].checks == ()
    assert [c.key for c in cat["squat"].checks] == ["depth", "descent", "lean"]
    assert [c.key for c in cat["bench_press"].checks] == ["lockout"]
    assert cat["chest_fly"].checks[1] == Check("depth", "Depth", "°", 0, "min", 90.0, "Not down to shoulder level")
    assert "checks" not in cat["squat"].summary()  # clients get them in the live view's last_set


def test_a_check_may_set_its_digits_and_an_exercise_may_have_none(tmp_path):
    path = tmp_path / "ok.yaml"
    path.write_text(
        "exercises:\n  x:\n    name: X\n    checks:\n"
        "      a: {label: ' L ', measure: {}, unit: s, digits: 2, aim: {max: 2.5}, missed: ' M '}\n  y: {name: Y}\n"
    )
    cat = load_catalogue(path)
    assert cat["x"].checks == (Check("a", "L", "s", 2, "max", 2.5, "M"),) and cat["y"].checks == ()


@pytest.mark.parametrize(
    ("check", "match"),
    [
        ("{label: L, measure: {}, unit: s, aim: {max: 1, min: 0}, missed: M}", "exactly one of max or min"),
        ("{label: L, measure: {}, unit: s, aim: {below: 1}, missed: M}", "exactly one of max or min"),
        ("{label: L, measure: {}, unit: s, aim: {max: fast}, missed: M}", "a number"),
        ("{label: L, measure: {}, unit: s, aim: {max: .nan}, missed: M}", "a number"),
        ("{label: L, measure: {}, unit: s, aim: {max: true}, missed: M}", "a number"),
        ("{label: L, measure: {}, unit: s, aim: {min: 0}, missed: M}", "aim's min must be more than 0 s, got 0"),
        ("{label: L, measure: {}, unit: s, aim: {max: -1.5}, missed: M}", "more than 0 s"),
        ("{label: L, measure: {}, unit: °, aim: {max: 181}, missed: M}", "aim's max must be 0-180°, got 181"),
        ("{label: L, measure: {}, unit: °, aim: {min: -1}, missed: M}", "0-180°"),
        ("{label: L, measure: {}, unit: kg, aim: {max: 1}, missed: M}", "unknown unit"),
        ("{label: L, measure: {}, unit: [s], aim: {max: 1}, missed: M}", "unknown unit"),
        ("{label: L, measure: {}, unit: s, digits: 4, aim: {max: 1}, missed: M}", "digits"),
        ("{label: Twenty-one characters!, measure: {}, unit: s, aim: {max: 1}, missed: M}", "label"),
        ("{label: '  ', measure: {}, unit: s, aim: {max: 1}, missed: M}", "label"),
        ("{label: L, measure: {}, unit: s, aim: {max: 1}, missed: " + "x" * 41 + "}", "missed"),
        ("{label: L, measure: {}, unit: s, aim: {max: 1}}", "missing"),
        ("{label: L, measure: {}, unit: s, aim: {max: 1}, missed: M, colour: red}", "unknown key"),
        ("[L, s]", "expected a mapping"),
    ],
)  # fmt: skip
def test_a_bad_check_is_refused(tmp_path, check, match):
    path = tmp_path / "bad.yaml"
    path.write_text(f"exercises:\n  x:\n    name: X\n    checks:\n      a: {check}\n")
    with pytest.raises(ValueError, match=match):
        load_catalogue(path)


def test_a_name_given_twice_is_refused(tmp_path):
    """safe_load would keep the second silently: a check or an exercise would replace the first."""
    path = tmp_path / "dup.yaml"
    check = "{label: L, measure: {}, unit: s, aim: {max: 1}, missed: M}"
    path.write_text(f"exercises:\n  x:\n    name: X\n    checks:\n      a: {check}\n      a: {check}\n")
    with pytest.raises(ValueError, match="duplicate key 'a' \\(line 6\\)"):
        load_catalogue(path)
    path.write_text("exercises:\n  x: {name: X}\n  x: {name: Y}\n")
    with pytest.raises(ValueError, match="duplicate key 'x'"):
        load_catalogue(path)
    path.write_text("base: &b {name: X}\nexercises:\n  x: {<<: *b, sides: each}\n")  # a merge key is not a duplicate
    assert load_catalogue(path)["x"].per_side


def test_a_bad_check_name_or_checks_that_are_not_a_mapping_are_refused(tmp_path):
    path = tmp_path / "bad.yaml"
    for checks, match in (("{Lean-Back: {}}", "snake_case"), ("[a, b]", "mapping of check name")):
        path.write_text(f"exercises:\n  x: {{name: X, checks: {checks}}}\n")
        with pytest.raises(ValueError, match=match):
            load_catalogue(path)


def test_set_gap_seconds_is_optional_and_checked(tmp_path):
    ok = tmp_path / "ok.yaml"
    ok.write_text("exercises:\n  x: {name: X, set_gap_seconds: 15}\n  y: {name: Y}\n")
    cat = load_catalogue(ok)
    assert cat["x"].set_gap_s == 15.0 and cat["y"].set_gap_s is None
    for bad in ("0", "-1", "'15'", "true"):
        path = tmp_path / "bad.yaml"
        path.write_text(f"exercises:\n  x: {{name: X, set_gap_seconds: {bad}}}\n")
        with pytest.raises(ValueError, match="set_gap_seconds"):
            load_catalogue(path)


@pytest.mark.parametrize(("unit", "edges"), [("s", [0.001]), ("°", [0, 180])])
def test_an_aim_at_the_edge_of_its_units_range_is_accepted(tmp_path, unit, edges):
    """The same ranges as a coaching record's targets (coaching.target_problems), so the YAML cannot set an aim a
    record could not."""
    for edge in edges:
        path = tmp_path / "ok.yaml"
        check = f"{{label: L, measure: {{}}, unit: {unit}, aim: {{max: {edge}}}, missed: M}}"
        path.write_text(f"exercises:\n  x:\n    name: X\n    checks:\n      a: {check}\n")
        assert load_catalogue(path)["x"].checks[0].target == edge


def test_every_unit_says_what_numbers_it_allows():
    for unit in UNITS.values():
        assert isinstance(unit.digits, int) and callable(unit.fits) and unit.allowed


def test_history_only_exercises_join_the_catalogue_unoffered():
    cat = load_catalogue(DEFAULT_EXERCISES)
    plank, press = cat["plank"], cat["single_arm_landmine_press"]
    assert not plank.picker and not plank.counted and plank.views is None and plank.measure == "time"
    assert press.category == "barbell" and press.measure == "reps" and cat["leg_press"].category == "machine"
    assert cat["squat"].picker and cat["farmers_walk"].picker
    assert len([ex for ex in cat.values() if not ex.picker]) == 25
    assert set(load_catalogue(DEFAULT_EXERCISES, history=None)) == {s for s, ex in cat.items() if ex.picker}


def test_a_history_only_exercise_is_in_one_file_and_has_no_counter(tmp_path):
    twice = tmp_path / "twice.yaml"
    twice.write_text("exercises:\n  squat: {name: Squat, category: barbell}\n")
    with pytest.raises(ValueError, match="squat already in"):
        load_catalogue(DEFAULT_EXERCISES, history=twice)
    counted = tmp_path / "counted.yaml"
    counted.write_text("exercises:\n  thing: {name: Thing, signal: knee_angle, counter: {rest_threshold: 1}}\n")
    with pytest.raises(ValueError, match="has no counter"):
        load_catalogue(DEFAULT_EXERCISES, history=counted)
    assert HISTORY_EXERCISES.exists()
