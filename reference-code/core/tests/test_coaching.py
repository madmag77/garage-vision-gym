"""Coaching records (form-feedback spec §3): what a new version may hold."""

import pytest
from pydantic import ValidationError

from gymcore.coaching import Coaching, CoachingIn, aims, headline, judge_rep, last_set_summary, target_problems
from gymcore.exercises import Check

from fakes import COACHING_SEED


def test_the_seed_record_is_valid():
    body = CoachingIn.model_validate(COACHING_SEED)
    assert body.cues == COACHING_SEED["cues"] and body.source == "manual" and body.note == COACHING_SEED["note"]
    assert body.targets_dict() == {"lowering": 1.5, "twist": 6.0}


def test_the_source_defaults_to_manual_and_every_target_is_optional():
    body = CoachingIn.model_validate({"cues": [], "targets": {}})
    assert body.source == "manual" and body.note is None and body.targets_dict() == {}
    assert CoachingIn.model_validate({"cues": []}).targets_dict() == {}  # no targets: the YAML aims
    assert CoachingIn.model_validate({"cues": [], "targets": {"hips_first": -2}}).targets_dict() == {"hips_first": -2.0}


def test_cues_are_trimmed():
    assert CoachingIn.model_validate({"cues": ["  Flat back "], "targets": {}}).cues == ["Flat back"]


INVALID = [
    ({"cues": ["One", "Two", "Three", "Four", "Five"]}, "cues"),  # at most 4
    ({"cues": ["  "]}, "cues"),  # 1-60 characters
    ({"cues": ["x" * 61]}, "cues"),
    ({"targets": {"lowering": 1.5, "Torso-Rise": 3}}, "Torso-Rise"),  # a check name is snake_case
    ({"source": "ai"}, "source"),
    ({"colour": "red"}, "colour"),  # unknown field
    ({"targets": {"lowering": True}}, "lowering"),  # no booleans or number strings
    ({"targets": {"torso_rise": False}}, "torso_rise"),
    ({"targets": {"lowering": "2"}}, "lowering"),
    ({"targets": {"lowering": None}}, "lowering"),
    ({"targets": {"lowering": float("nan")}}, "lowering"),  # finite numbers only
    ({"targets": {"torso_rise": float("inf")}}, "torso_rise"),
    ({"targets": {"torso_rise": float("-inf")}}, "torso_rise"),
    ({"targets": [1.5]}, "targets"),
    ({"note": "x" * 501}, "note"),  # at most 500 characters
]


@pytest.mark.parametrize("change, where", INVALID)
def test_an_invalid_record_is_refused_with_the_reason(change, where):
    with pytest.raises(ValidationError) as info:
        CoachingIn.model_validate({**COACHING_SEED, **change})
    assert any(where in [str(part) for part in e["loc"]] for e in info.value.errors())


def test_nan_and_infinity_in_json_are_refused():
    for value in ("NaN", "Infinity", "-Infinity"):
        with pytest.raises(ValidationError, match="lowering"):
            CoachingIn.model_validate_json(f'{{"cues": [], "targets": {{"lowering": {value}}}}}')


def test_the_live_views_coaching():
    assert Coaching(("Flat back",), {"lowering": 1.5}).view() == {"cues": ["Flat back"], "targets": {"lowering": 1.5}}


def test_a_cue_of_exactly_60_characters_is_valid():
    assert CoachingIn.model_validate({"cues": ["x" * 60], "targets": {}}).cues == ["x" * 60]


def test_an_int_target_is_accepted():
    assert CoachingIn.model_validate({"cues": [], "targets": {"lowering": 2}}).targets_dict() == {"lowering": 2.0}


def test_the_note_is_trimmed_empty_becomes_none_and_500_characters_fit():
    def note(value):
        return CoachingIn.model_validate({"cues": [], "targets": {}, "note": value}).note

    assert note("  why  ") == "why"
    assert note("   ") is None and note("") is None
    assert note("x" * 500) == "x" * 500


LOWERING = Check("lowering", "Lowering", "s", 1, "min", 1.5, "Lowered too fast")
RISE = Check("torso_rise", "Torso rise", "°", 0, "max", 6.0, "Torso lifted")
ROW = (LOWERING, RISE)


def test_a_coaching_target_overrides_the_yaml_aim_in_its_direction():
    got = aims(ROW, {"torso_rise": 8, "unknown": 3})
    assert [(c.key, c.aim, c.target) for c in got] == [("lowering", "min", 1.5), ("torso_rise", "max", 8.0)]
    assert aims(ROW, {}) == ROW and aims((), {"lowering": 2}) == ()
    assert aims(ROW, {"lowering": True})[0].target == 1.5  # not a number (a hand-edited row): the YAML aim


@pytest.mark.parametrize(
    ("targets", "problem"),
    [
        ({}, None),
        ({"lowering": 0.1, "torso_rise": 0}, None),
        ({"torso_rise": 180}, None),
        ({"torso_rise": 8, "min_lower_s": 1.5}, "row has no check(s) min_lower_s; its checks: lowering, torso_rise"),
        ({"lowering": -5}, "row: lowering must be more than 0 s, got -5"),
        ({"lowering": 0}, "row: lowering must be more than 0 s, got 0"),
        ({"torso_rise": -1}, "row: torso_rise must be 0-180°, got -1"),
        ({"torso_rise": 180.5}, "row: torso_rise must be 0-180°, got 180.5"),
        ({"lowering": 0, "torso_rise": 200, "max_twist": 3},
         "row has no check(s) max_twist; its checks: lowering, torso_rise. "
         "row: lowering must be more than 0 s, got 0. row: torso_rise must be 0-180°, got 200"),
    ],
)  # fmt: skip
def test_a_targets_name_and_range_are_checked_in_one_message(targets, problem):
    assert target_problems("row", ROW, targets) == problem


def test_an_exercise_without_checks_takes_no_targets():
    assert target_problems("squat", (), {}) is None
    assert target_problems("squat", (), {"lowering": 1.5}) == "squat has no check(s) lowering; its checks: none"


@pytest.mark.parametrize(
    ("vision", "form"),
    [
        ({"lowering": 1.5, "torso_rise": 6.0}, []),  # at the aim is on target
        ({"lowering": 1.6, "torso_rise": 5.9}, []),
        ({"lowering": 1.4, "torso_rise": 6.1}, ["lowering", "torso_rise"]),
        ({"torso_rise": 7, "lowering": 1.0}, ["lowering", "torso_rise"]),  # in YAML order, not vision's
        ({"lowering": None, "torso_rise": 7}, ["torso_rise"]),
        ({}, []),
        ({"lowering": "fast", "torso_rise": True}, []),  # not numbers: not judged
        ({"lowering": float("nan"), "torso_rise": float("inf")}, []),
    ],
)
def test_a_rep_is_judged_against_each_aim(vision, form):
    got = judge_rep(ROW, vision)
    assert got["form"] == form and set(got) == {"lowering", "torso_rise", "form"}


def test_a_rep_keeps_the_checks_values_only():
    assert judge_rep(ROW, {"lowering": 0.8, "torso_rise": 11.5, "grip": 3}) == {
        "lowering": 0.8, "torso_rise": 11.5, "form": ["lowering", "torso_rise"]}  # fmt: skip
    assert judge_rep(ROW, {"torso_rise": "high"}) == {"lowering": None, "torso_rise": None, "form": []}
    assert judge_rep((), {"torso_rise_deg": 11.5}) == {"form": []}  # an exercise without checks


def _judged(*pairs):
    return [judge_rep(ROW, {"lowering": low, "torso_rise": rise}) for low, rise in pairs]


def test_the_summary_has_one_entry_per_check_with_its_median_and_counts():
    s = last_set_summary(3, 35, 4, {"left": 2, "right": 2}, _judged((0.8, 12), (0.6, 13), (1.6, 4), (None, 11)), ROW)
    assert s["checks"] == [
        {"key": "lowering", "label": "Lowering", "unit": "s", "digits": 1, "value": 0.8, "aim": {"min": 1.5},
         "missed": 2, "measured": 3, "worst": {"rep": 2, "value": 0.6}},
        {"key": "torso_rise", "label": "Torso rise", "unit": "°", "digits": 0, "value": 12.0, "aim": {"max": 6.0},
         "missed": 3, "measured": 4, "worst": {"rep": 2, "value": 13.0}},
    ]  # fmt: skip
    assert s["headline"] == "Lowered too fast on 2 of 4 reps. Torso lifted on 3."
    assert s["good"] is False and s["position"] == 3 and s["reps_by_side"] == {"left": 2, "right": 2}
    assert set(s) == {"position", "weight_kg", "reps", "reps_by_side", "checks", "good", "headline"}
    assert s["weight_kg"] == 35 and s["reps"] == 4


@pytest.mark.parametrize(
    ("missed", "n", "text"),
    [((13, 11), 13, "Lowered too fast on all 13 reps. Torso lifted on 11."),
     ((13, 13), 13, "Lowered too fast on all 13 reps. Torso lifted on all 13."),
     ((3, 0), 8, "Lowered too fast on 3 of 8 reps."),
     ((2, 2), 2, "Lowered too fast on both reps. Torso lifted on both."),
     ((0, 2), 2, "Torso lifted on both reps."),
     ((1, 1), 1, "Lowered too fast on 1 rep. Torso lifted on 1 rep."),  # not "on 1." in a one-rep set
     ((1, 1), 5, "Lowered too fast on 1 rep. Torso lifted on 1."),
     ((1, 0), 1, "Lowered too fast on 1 rep."),
     ((0, 1), 5, "Torso lifted on 1 rep."),
     ((0, 4), 4, "Torso lifted on all 4 reps.")],
)  # fmt: skip
def test_the_headline_names_each_missed_check_in_yaml_order(missed, n, text):
    entries = [{"missed": k, "measured": n} for k in missed]
    assert headline(n, ROW, entries) == text


def test_a_clean_set_and_a_set_with_no_reading():
    assert headline(5, ROW, [{"missed": 0, "measured": 5}, {"missed": 0, "measured": 5}]) == (
        "Good set: lowering and torso rise on target."
    )
    assert headline(5, ROW, [{"missed": 0, "measured": 5}, {"missed": 0, "measured": 0}]) == (
        "Good set: lowering on target."
    )
    assert headline(5, ROW, [{"missed": 0, "measured": 0}] * 2) == "No lowering or torso rise reading for this set."
    three = (*ROW, Check("lean_back", "Lean back", "°", 0, "max", 10.0, "Leaned back"))
    assert headline(2, three, [{"missed": 0, "measured": 2}] * 3) == (
        "Good set: lowering, torso rise and lean back on target."
    )
    assert headline(2, three, [{"missed": 0, "measured": 0}] * 3) == (
        "No lowering, torso rise or lean back reading for this set."
    )


def test_a_good_set_and_one_with_nothing_measured():
    good = last_set_summary(1, 30.0, 2, None, _judged((1.6, 2.0), (1.8, 3.0)), ROW)
    assert good["good"] is True and good["headline"] == "Good set: lowering and torso rise on target."
    assert [e["value"] for e in good["checks"]] == [1.7, 3.0]
    old = [{"lower_s": 0.8, "torso_rise_deg": 11.5, "form": ["rushed"]}, {}]  # before the checks; before M4.5
    blind = last_set_summary(1, 30.0, 2, None, old, ROW)
    assert blind["good"] is False and [(e["value"], e["missed"], e["measured"]) for e in blind["checks"]] == [
        (None, 0, 0), (None, 0, 0)]  # fmt: skip
    assert blind["headline"] == "No lowering or torso rise reading for this set."


def test_the_worst_missed_rep_is_the_one_furthest_from_the_aim_by_its_place_in_the_set():
    """The tile's "rep 1: 0.6 s": a median can meet the aim while a rep missed it. The rep is its place among the
    set's full reps (a rep without a value still takes its place); a tie goes to the earlier rep."""
    squat = aims(ROW, {"lowering": 0.8})
    s = last_set_summary(1, 60, 5, None, _judged((1.0, 3), (None, 7), (0.64, 9), (1.1, 2), (0.6, 9)), squat)
    lowering, rise = s["checks"]
    assert lowering["value"] == 0.8 and lowering["missed"] == 2 and lowering["worst"] == {"rep": 5, "value": 0.6}
    assert rise["missed"] == 3 and rise["worst"] == {"rep": 3, "value": 9.0}  # 9 on reps 3 and 5: the earlier
    s = last_set_summary(1, 60, 3, None, _judged((0.6, 2), (1.0, 3), (1.0, 2)), squat)
    assert s["checks"][0]["value"] == 1.0 and s["checks"][0]["worst"] == {"rep": 1, "value": 0.6}  # median on aim


def test_nothing_missed_no_worst_rep():
    good = last_set_summary(1, 30.0, 2, None, _judged((1.6, 2.0), (1.5, 6.0)), ROW)  # at the aim is on target
    assert [e["worst"] for e in good["checks"]] == [None, None]
    blind = last_set_summary(1, 30.0, 1, None, [{}], ROW)
    assert [e["worst"] for e in blind["checks"]] == [None, None]


def test_the_worst_value_is_rounded_like_the_median():
    s = last_set_summary(1, 20, 2, None, _judged((1.25, 6.5), (1.6, 2)), ROW)
    assert [e["worst"] for e in s["checks"]] == [{"rep": 1, "value": 1.3}, {"rep": 1, "value": 7.0}]


def test_no_checks_no_summary():
    assert last_set_summary(1, 60, 5, None, _judged((1.0, 1.0)), ()) is None


def test_medians_round_half_away_from_zero_to_the_checks_digits():
    s = last_set_summary(1, 20, 2, None, _judged((1.2, 2), (1.3, 3)), ROW)
    assert [e["value"] for e in s["checks"]] == [1.3, 3.0]  # 1.25 -> 1.3; 2.5 -> 3
    s = last_set_summary(1, 20, 2, None, _judged((0.84, -3), (None, -2)), ROW)
    assert [e["value"] for e in s["checks"]] == [0.8, -3.0]  # -2.5 -> -3
    two = (Check("t", "T", "s", 2, "min", 1.0, "M"),)
    assert last_set_summary(1, 20, 2, None, [{"t": 1.004}, {"t": 1.001}], two)["checks"][0]["value"] == 1.0


def test_the_counts_follow_the_aims_the_summary_shows_not_the_stored_flags():
    """A rep judged before a change of aims (core restarted after a mid-exercise PUT) is counted against the aims
    the summary carries, so its numbers and its counts agree."""
    stale = [{"lowering": 1.6, "torso_rise": 15.0, "form": []}]
    summary = last_set_summary(1, 30.0, 1, None, stale, ROW)
    assert [e["missed"] for e in summary["checks"]] == [0, 1] and summary["good"] is False
    assert summary["headline"] == "Torso lifted on 1 rep."
    relaxed = last_set_summary(1, 30.0, 1, None, _judged((1.2, 8.0)), aims(ROW, {"lowering": 1.0, "torso_rise": 10}))
    assert [e["missed"] for e in relaxed["checks"]] == [0, 0] and relaxed["good"] is True
    assert [e["aim"] for e in relaxed["checks"]] == [{"min": 1.0}, {"max": 10.0}]
