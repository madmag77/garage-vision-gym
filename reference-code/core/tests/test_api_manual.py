"""Manual sets through the API, against Postgres (manual-exercises spec §2)."""

import pytest
from fastapi.testclient import TestClient

from conftest import Stack, make_stack
from fakes import T0

pytestmark = pytest.mark.db


def test_a_farmers_walk_set_is_started_ended_and_recorded(stack):
    stack.post("/sessions", status=201)
    stack.post("/sessions/current/exercise", {"slug": "farmers_walk"})
    stack.flush()
    assert stack.vision.modes()[-1] == ("watching", None)
    stack.post("/sessions/current/weight", {"kg": 60, "source": "watch"})
    stack.clock.t = T0 + 10
    state = stack.post("/sessions/current/set/start")
    assert state["state"] == "set" and state["exercise"]["measure"] == "distance"
    stack.flush()
    (start,) = stack.vision.of("record_start")
    stack.clock.t = T0 + 40
    state = stack.post("/sessions/current/set/end")
    (s,) = state["sets"]
    assert s["distance_m"] == 0.0 and s["weight_kg"] == 60 and not s["open"]
    stack.flush()
    (stop,) = stack.vision.of("record_stop")
    assert stop["clip"] == start["clip"] and stop["t_to"] == T0 + 42 and stack.vision.of("reset_set") == []


def test_start_set_conflicts_for_a_counted_exercise(stack):
    stack.post("/sessions", status=201)
    stack.post("/sessions/current/set/start", status=409)
    stack.post("/sessions/current/exercise", {"slug": "squat"})
    assert "don't count" in stack.post("/sessions/current/set/start", status=409)["detail"]


def test_a_restarted_core_keeps_the_open_manual_set(stack, db_url):
    stack.post("/sessions", status=201)
    stack.post("/sessions/current/exercise", {"slug": "side_plank"})
    stack.clock.t = T0 + 10
    stack.post("/sessions/current/set/start")
    stack.flush()
    app, _, _ = make_stack(db_url, clock=stack.clock, vision=stack.vision)  # core restarts; vision keeps running
    with TestClient(app) as client:
        again = Stack(client, stack.vision, stack.clock, app.state.core, app)
        assert again.state()["state"] == "set"
        assert again.core.link.desired == ("watching", None)  # not "active": nothing to count
        again.flush()
        assert len(stack.vision.of("record_start")) == 2  # the open set's clip start, resent (vision keeps one)
        again.clock.t = T0 + 70
        (s,) = again.post("/sessions/current/set/end")["sets"]
        assert s["duration_s"] == 60.0
