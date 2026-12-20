"""Form feedback through the whole app: coaching from the API, reps from vision, metrics in Postgres."""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from gymcore.models import RepRow

from conftest import AUTH, make_stack
from fakes import COACHING_SEED, T0, rep

pytestmark = pytest.mark.db


async def _metrics(db):
    async with db.sessions() as s:
        return [m for (m,) in (await s.execute(select(RepRow.metrics).order_by(RepRow.t_end))).all()]


def _row(stack, t_end, count, lower, rise, side="left"):
    by_side = {"left": count, "right": 0} if side == "left" else {"left": 0, "right": count}
    stack.event(rep(t_end, exercise="dumbbell_row", count=count, side=side, by_side=by_side, t_far=t_end - lower,
                    metrics={"lowering": lower, "twist": rise}), at=t_end + 0.05)  # fmt: skip


def test_reps_are_judged_against_the_coaching_and_stored(stack):
    stack.call("PUT", "/coaching/dumbbell_row", COACHING_SEED)
    stack.post("/sessions", status=201)
    stack.post("/sessions/current/exercise", {"slug": "dumbbell_row"})
    _row(stack, T0 + 10, 1, 0.8, 11.5)
    _row(stack, T0 + 13, 2, 1.7, 3.0)
    assert stack.client.portal.call(_metrics, stack.core.db) == [
        {"lowering": 0.8, "twist": 11.5, "form": ["lowering", "twist"]},
        {"lowering": 1.7, "twist": 3.0, "form": []},
    ]


def test_a_put_mid_workout_applies_from_the_next_change_of_exercise(stack):
    stack.call("PUT", "/coaching/dumbbell_row", COACHING_SEED)  # 1.5 s, 6 degrees
    stack.post("/sessions", status=201)
    stack.post("/sessions/current/exercise", {"slug": "dumbbell_row"})
    stricter = {**COACHING_SEED, "targets": {"lowering": 2.0, "twist": 3.0}}
    stack.call("PUT", "/coaching/dumbbell_row", stricter)
    stack.post("/sessions/current/exercise", {"slug": "dumbbell_row"})  # the same exercise: nothing is read again
    _row(stack, T0 + 10, 1, 1.7, 5.0)
    assert stack.client.portal.call(_metrics, stack.core.db) == [
        {"lowering": 1.7, "twist": 5.0, "form": []},  # the stricter targets would flag both
    ]


def test_the_live_view_sums_up_each_set_and_keeps_it_across_a_restart(stack, db_url):
    stack.call("PUT", "/coaching/dumbbell_row", COACHING_SEED)
    stack.post("/sessions", status=201)
    view = stack.post("/sessions/current/exercise", {"slug": "dumbbell_row"})
    assert view["coaching"]["cues"] == COACHING_SEED["cues"] and view["last_set"] is None
    _row(stack, T0 + 10, 1, 0.8, 11.5)
    _row(stack, T0 + 13, 2, 0.7, 12.5)
    assert stack.state()["last_set"] is None  # the set is open
    stack.post("/sessions/current/set/end")
    last = stack.state()["last_set"]
    assert (last["position"], last["reps"]) == (1, 2)
    assert [(e["key"], e["value"], e["aim"]) for e in last["checks"]] == [
        ("lowering", 0.8, {"min": 1.5}), ("twist", 12.0, {"max": 6.0})]  # fmt: skip
    assert last["headline"] == "Lowered too fast on both reps. Shoulders twisted on both." and last["good"] is False

    app, _, _ = make_stack(db_url, clock=stack.clock, vision=stack.vision)  # core restarts
    with TestClient(app) as client:
        again = client.get("/sessions/current", headers=AUTH).json()
    assert again["last_set"] == last and again["coaching"] == stack.state()["coaching"]


def test_a_new_version_applies_from_the_next_exercise_choice(stack):
    stack.post("/sessions", status=201)
    assert stack.post("/sessions/current/exercise", {"slug": "dumbbell_row"})["coaching"] is None
    stack.call("PUT", "/coaching/dumbbell_row", COACHING_SEED)
    assert stack.state()["coaching"] is None  # not mid-exercise
    stack.post("/sessions/current/exercise", {"slug": "squat"})
    assert stack.post("/sessions/current/exercise", {"slug": "dumbbell_row"})["coaching"]["targets"] == {
        "lowering": 1.5, "twist": 6.0}  # fmt: skip
