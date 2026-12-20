"""Form checks are declared per exercise in exercises.yaml; the loader turns each `measure` into a Measure from a
fixed vocabulary and refuses anything else, so a misspelt check fails at start-up instead of checking nothing."""

import pytest

from gymvision.checks import CheckDef, Measure, parse_checks
from gymvision.exercises import load_exercises

BASE = """
exercises:
  press:
    name: Press
    category: barbell
    signal: wrist_height
    views: side_only
    counter: {rest_threshold: 0.75, far_threshold: 0.4, full_rom_threshold: 0.25}
"""


def _with_checks(tmp_path, checks_yaml):
    path = tmp_path / "ex.yaml"
    path.write_text(BASE + "    checks:\n" + "".join(f"      {line}\n" for line in checks_yaml.strip().splitlines()))
    return load_exercises(path)["press"]


def _check(**over):
    check = {"label": "Lean back", "measure": {"of": "torso_tilt", "over": "rep", "take": "max"}, "unit": "°",
             "aim": {"max": 10}, "missed": "Leaned back"}  # fmt: skip
    check.update(over)
    return check


@pytest.mark.parametrize(
    ("measure", "expected"),
    [
        ({"of": "elbow_angle", "at": "rest_peak"}, Measure("at", ("elbow_angle",), ("rest_peak",))),
        ({"of": "torso_tilt", "over": "rep", "take": "max"},
         Measure("over", ("torso_tilt",), span=("start", "end"), take="max")),
        ({"of": "torso_tilt", "over": ["bar_off_floor", "bar_at_knee"], "take": "gain"},
         Measure("over", ("torso_tilt",), span=("bar_off_floor", "bar_at_knee"), take="gain")),
        ({"change": "torso_tilt", "from": "start", "to": "far"}, Measure("change", ("torso_tilt",), ("start", "far"))),
        ({"time_s": ["leave_far", "end"]}, Measure("time_s", (), ("leave_far", "end"))),
    ],
)  # fmt: skip
def test_each_form_of_measure_parses(measure, expected):
    (check,) = parse_checks("press", {"lean_back": _check(measure=measure)})
    assert check == CheckDef("lean_back", expected, 0)


def test_digits_default_from_the_unit_and_can_be_set():
    checks = parse_checks("x", {"a": _check(unit="s"), "b": _check(unit="°"), "c": _check(unit="s", digits=2)})
    assert [c.digits for c in checks] == [1, 0, 2]


def test_a_measure_names_the_late_moments_it_waits_for():
    """Moments after the rep's end (rest_peak, bar_on_floor): the live counter holds the rep's event for them."""

    def late(measure):
        (check,) = parse_checks("x", {"a": _check(measure=measure)})
        return check.measure.late_moments

    assert late({"of": "elbow_angle", "at": "rest_peak"}) == {"rest_peak"}
    assert late({"of": "torso_tilt", "over": "rep", "take": "max"}) == set()
    assert late({"of": "elbow_angle", "over": ["end", "rest_peak"], "take": "max"}) == {"rest_peak"}
    assert late({"time_s": ["leave_far", "bar_on_floor"]}) == {"bar_on_floor"}
    assert late({"time_s": ["far", "end"]}) == set()


@pytest.mark.parametrize(
    ("over", "match"),
    [
        ({"measure": {"of": "elbow", "at": "far"}}, "unknown quantity 'elbow'"),
        ({"measure": {"of": "elbow_angle", "at": "top"}}, "unknown moment 'top'"),
        ({"measure": {"of": "torso_tilt", "over": "up", "take": "max"}}, "unknown phase 'up'"),
        ({"measure": {"of": "torso_tilt", "over": "rep", "take": "mean"}}, "unknown take 'mean'"),
        ({"measure": {"time_s": ["far"]}}, "time_s takes a list of two"),
        ({"measure": {"of": "torso_tilt", "at": "far", "take": "max"}}, "is none of"),
        ({"measure": "torso_tilt"}, "measure must be a mapping"),
        ({"measure": {"time_s": ["far", "far"]}}, "names the same moment twice"),
        ({"measure": {"change": "torso_tilt", "from": "far", "to": "far"}}, "names the same moment twice"),
        ({"measure": {"of": "torso_tilt", "over": ["far", "far"], "take": "max"}}, "names the same moment twice"),
        ({"measure": {"of": "torso_tilt", "over": ["far", "top"], "take": "max"}}, "unknown moment 'top'"),
        ({"measure": {"time_s": ["prev_end", "start"]}}, "unknown moment 'prev_end'"),  # the counter's own
        ({"measure": {"of": "torso_tilt", "over": ["far"], "take": "max"}}, "over takes a list of two"),
        ({"measure": {"lead_s": ["torso_tilt", "elbow_angle"], "over": "out"}}, "is none of"),  # no longer a form
        ({"measure": {"of": "hip_height", "at": "far"}}, "unknown quantity 'hip_height'"),  # no longer a quantity
        ({"unit": "deg"}, "unknown unit 'deg'"),
        ({"digits": 4}, "digits must be 0-3"),
        ({"digits": True}, "digits must be 0-3"),
        ({"colour": "red"}, "unknown key"),
    ],
)  # fmt: skip
def test_a_bad_check_is_refused(over, match):
    with pytest.raises(ValueError, match=match):
        parse_checks("press", {"lean_back": _check(**over)})


@pytest.mark.parametrize("missing", ["label", "measure", "unit", "aim", "missed"])
def test_a_check_missing_a_key_is_refused(missing):
    check = _check()
    del check[missing]
    with pytest.raises(ValueError, match=f"missing key.*{missing}"):
        parse_checks("press", {"lean_back": check})


@pytest.mark.parametrize("key", ["LeanBack", "lean-back", "1st", ""])
def test_a_check_name_is_snake_case(key):
    with pytest.raises(ValueError, match="snake_case"):
        parse_checks("press", {key: _check()})


def test_checks_load_with_the_exercise(tmp_path):
    ex = _with_checks(tmp_path, """
lean_back: {label: Lean back, measure: {of: torso_tilt, over: rep, take: max}, unit: °, aim: {max: 10}, missed: Lean}
lockout: {label: Lockout, measure: {of: elbow_angle, at: rest_peak}, unit: °, aim: {min: 165}, missed: Short}
""")  # fmt: skip
    assert [c.key for c in ex.checks] == ["lean_back", "lockout"]


def test_an_exercise_without_checks_has_none(tmp_path):
    path = tmp_path / "ex.yaml"
    path.write_text(BASE)
    assert load_exercises(path)["press"].checks == ()


def test_a_key_given_twice_in_the_file_is_refused(tmp_path):
    """safe_load keeps the last of two equal keys without a word: a second `lean_back` would replace the first."""
    with pytest.raises(ValueError, match="duplicate key 'lean_back'"):
        _with_checks(tmp_path, """
lean_back: {label: A, measure: {of: torso_tilt, over: rep, take: max}, unit: °, aim: {max: 10}, missed: A}
lean_back: {label: B, measure: {of: torso_tilt, over: rep, take: max}, unit: °, aim: {max: 10}, missed: B}
""")  # fmt: skip
