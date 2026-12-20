"""Progress (progress spec §1): each exercise's numbers by workout, its records, and the days trained."""

import uuid

import pytest

from gymcore.config import DEFAULT_EXERCISES
from gymcore.exercises import load_catalogue
from gymcore.guides import GUIDES, guide
from gymcore.progress import Done, exercise_progress, work_sets

from fakes import T0, rep

U = uuid.UUID


def _done(session, weight=None, reps=0, by_side=None, distance=None, duration=None):
    return Done(U(int=session), T0 + 86400 * session, weight, reps, by_side, distance, duration)


def _progress(sets, category="barbell", measure="reps"):
    metrics, points, records = exercise_progress(sets, category, measure)
    return metrics, points, {r["metric"]: r for r in records}


def test_a_workouts_point_has_its_best_set_and_its_total():
    metrics, points, _ = _progress([_done(1, 60, 10), _done(1, 70, 5), _done(2, 70, 6)])
    assert metrics == ["weight_kg", "e1rm_kg", "set_volume_kg", "volume_kg"]
    assert [p["session_id"] for p in points] == [str(U(int=1)), str(U(int=2))]
    assert points[0] | {"session_id": None, "at": None} == {
        "session_id": None, "at": None, "weight_kg": 70, "e1rm_kg": 81.7, "set_volume_kg": 600, "volume_kg": 950,
    }  # fmt: skip


def test_the_one_rep_max_takes_sets_of_at_most_12_reps_and_a_single_is_itself():
    assert _progress([_done(1, 100, 1)])[1][0]["e1rm_kg"] == 100
    assert _progress([_done(1, 60, 12)])[1][0]["e1rm_kg"] == 84
    metrics, points, _ = _progress([_done(1, 60, 13)])
    assert "e1rm_kg" not in metrics and points[0]["e1rm_kg"] is None and points[0]["volume_kg"] == 780


def test_a_one_arm_sets_one_rep_max_is_the_better_arms():
    point = _progress([_done(1, 30, 21, {"left": 10, "right": 11})], "dumbbell")[1][0]
    assert point["e1rm_kg"] == 41  # 30 x (1 + 11 / 30), not 21 reps
    assert point["volume_kg"] == 630


def test_a_bodyweight_exercise_has_reps_and_its_added_weight_only():
    metrics, points, records = _progress([_done(1, 25, 6), _done(2, None, 12), _done(3, 0, 10)], "bodyweight")
    assert metrics == ["reps", "weight_kg"]
    assert [(p["reps"], p["weight_kg"]) for p in points] == [(6, 25), (12, None), (10, None)]
    assert records["reps"]["value"] == 12 and records["weight_kg"]["value"] == 25
    assert _progress([_done(1, None, 20)], "bodyweight")[0] == ["reps"]


@pytest.mark.parametrize("measure, values, metrics", [
    ("time", {"duration": 45}, ["duration_s"]),
    ("distance", {"distance": 40, "weight": 60}, ["distance_m", "weight_kg"]),
    ("distance", {"distance": 2000, "weight": 0}, ["distance_m"]),
])  # fmt: skip
def test_timed_and_carried_sets_show_the_longest(measure, values, metrics):
    got, points, _ = _progress([_done(1, **values)], "dumbbell", measure)
    assert got == metrics and points[0][metrics[0]] == next(iter(values.values()))


def test_a_record_names_its_set_and_the_first_workout_that_reached_it():
    records = _progress([_done(1, 70, 5), _done(2, 70, 5), _done(2, 60, 10)])[2]
    assert records["weight_kg"] == {
        "metric": "weight_kg", "value": 70, "session_id": str(U(int=1)), "at": points_at(1), "weight_kg": 70,
        "reps": 5,
    }  # fmt: skip
    assert (records["set_volume_kg"]["value"], records["set_volume_kg"]["reps"]) == (600, 10)
    assert records["volume_kg"]["value"] == 950 and records["volume_kg"]["reps"] is None  # a workout's, not a set's


def points_at(session):
    return _progress([_done(session, 70, 5)])[1][0]["at"]


def test_a_set_without_a_number_makes_no_point():
    assert _progress([_done(1, 60, 0)]) == ([], [], {})


def test_warm_ups_before_the_days_weight_do_not_count_for_the_muscles():
    def count(*weights, category="barbell"):
        return work_sets([_done(1, kg, 5) for kg in weights], category, "reps")

    assert count(40, 60, 60, 60) == 3 and count(70, 95, 95, 95) == 3
    assert count(60, 80, 95, 100, 70) == 4  # 80 reaches 80%: counted, and so is the lighter set after the heavy ones
    assert count(20, 40, 47.5) == 2
    assert count(60, 60) == 2 and count() == 0
    assert count(None, None, 25, category="bodyweight") == 3
    assert work_sets([_done(1, 60, 0), _done(1, 60, 5)], "barbell", "reps") == 1  # no reps: not a set
    assert work_sets([_done(1, duration=40), _done(1, duration=30)], "machine", "time") == 2


def test_every_exercise_has_its_muscles_or_is_left_out_on_purpose():
    catalogue = load_catalogue(DEFAULT_EXERCISES)
    assert set(GUIDES) == set(catalogue)
    assert {k for k, g in GUIDES.items() if not g.primary} == {"rowing_machine", "cycling", "warm_up"}
    muscles = {m for g in GUIDES.values() for m in g.primary + g.secondary}
    assert muscles <= {
        "abdominals", "abductors", "adductors", "biceps", "calves", "chest", "forearms", "glutes", "hamstrings", "lats",
        "lower back", "middle back", "neck", "quadriceps", "shoulders", "traps", "triceps",
    }  # fmt: skip
    assert not any(set(g.primary) & set(g.secondary) for g in GUIDES.values())
    assert len(guide("squat").steps) == 5 and "past your toes" not in " ".join(guide("squat").steps)
    assert guide("nonsense").primary == ()


# through the API, against Postgres ------------------------------------------------------------------------------


def _set(stack, slug, start, reps, n=1, kg=None):
    stack.clock.t = start - 10
    stack.post("/sessions/current/exercise", {"slug": slug})
    if kg is not None:
        stack.post("/sessions/current/weight", {"kg": kg})
    for k in range(reps):
        stack.event(rep(start + 3 * k, set=n, count=k + 1, exercise=slug), at=start + 3 * k)


@pytest.mark.db
def test_progress_comes_from_the_stored_sets_and_follows_corrections(stack):
    assert stack.get("/progress/days") == [] and stack.get("/progress/exercises") == []
    first = stack.post("/sessions", status=201)["session"]["id"]
    _set(stack, "squat", T0 + 100, 5, kg=100)
    stack.post("/sessions/current/set/end")
    stack.post("/sessions/current/end", {"reason": "app"})
    stack.clock.t = T0 + 86400
    empty = stack.post("/sessions", status=201)["session"]["id"]  # nothing done yet: not a day trained
    assert [d["session_id"] for d in stack.get("/progress/days")] == [first]
    _set(stack, "squat", T0 + 86500, 3, kg=110)  # in progress: not counted yet
    assert len(stack.get("/progress/exercises/squat")["points"]) == 1
    stack.post("/sessions/current/set/end")
    days = stack.get("/progress/days")
    assert [(d["session_id"], d["sets"]) for d in days] == [(empty, 1), (first, 1)]
    (row,) = stack.get("/progress/exercises")
    assert (row["slug"], row["sessions"], row["last_at"]) == ("squat", 2, days[0]["started_at"])
    squat = stack.get("/progress/exercises/squat")
    assert squat["name"] and squat["category"] == "barbell" and squat["measure"] == "reps"
    assert [p["weight_kg"] for p in squat["points"]] == [100, 110]
    (only,) = stack.get(f"/sessions/{first}")["blocks"][0]["sets"]
    stack.call("PATCH", f"/sets/{only['id']}", {"weight_kg": 120})
    assert stack.get("/progress/exercises/squat")["records"][0]["value"] == 120


@pytest.mark.db
def test_an_exercise_without_sets_is_empty_and_an_unknown_one_is_404(stack):
    deadlift = stack.get("/progress/exercises/deadlift")
    assert deadlift["points"] == [] and deadlift["metrics"] == [] and deadlift["last_at"] is None
    stack.get("/progress/exercises/nonsense", status=404)


@pytest.mark.db
def test_the_muscles_sets_come_by_workout_without_warm_ups(stack):
    assert stack.get("/progress/muscles") == {"exercises": {}, "workouts": []}
    first = stack.post("/sessions", status=201)["session"]["id"]
    _set(stack, "squat", T0 + 100, 5, kg=40)
    stack.post("/sessions/current/set/end")
    _set(stack, "squat", T0 + 200, 5, n=2, kg=100)
    stack.post("/sessions/current/set/end")
    _set(stack, "bench_press", T0 + 300, 5, n=3, kg=60)  # in progress: not counted yet
    got = stack.get("/progress/muscles")
    assert [(w["session_id"], w["sets"]) for w in got["workouts"]] == [(first, {"squat": 1})]
    assert set(got["exercises"]) == {"squat"} and got["exercises"]["squat"]["primary"] == ["quadriceps"]
    stack.post("/sessions/current/set/end")
    assert stack.get("/progress/muscles")["workouts"][0]["sets"] == {"squat": 1, "bench_press": 1}


@pytest.mark.db
def test_an_exercise_has_its_guide_and_the_current_cues(stack):
    squat = stack.get("/progress/exercises/squat")
    assert squat["primary"] == ["quadriceps"] and "glutes" in squat["secondary"]
    assert squat["guide"][0].startswith("This exercise") and squat["cues"] == []
    stack.call("PUT", "/coaching/squat", {"cues": ["Chest up"], "targets": {}, "source": "manual"})
    assert stack.get("/progress/exercises/squat")["cues"] == ["Chest up"]
