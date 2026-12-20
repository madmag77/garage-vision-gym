"""The Watch's heart rate through the API, against Postgres (heart-rate spec §2)."""

import pytest
from fastapi.testclient import TestClient

from conftest import Stack, make_stack
from fakes import T0, TOKEN, rep

pytestmark = pytest.mark.db
RAW = {"Authorization": f"Bearer {TOKEN}", "Content-Type": "application/json"}


def _beat(stack, bpm, t, status=204):
    return stack.post("/sessions/current/heart-rate", {"bpm": bpm, "t": t}, status)


def _numbers(s):
    return s["hr_start"], s["hr_avg"], s["hr_max"]


def test_a_reading_needs_an_open_workout_and_a_plausible_bpm(stack):
    assert _beat(stack, 120, T0, status=409)["detail"] == "no workout in progress"
    stack.post("/sessions", status=201)
    for body in ({"bpm": 29, "t": T0}, {"bpm": 241, "t": T0}, {"bpm": 120}, {"t": T0}, {"bpm": "fast", "t": T0},
                 {"bpm": 120, "t": -1}, {"bpm": 120, "t": 5e9}):  # fmt: skip
        stack.post("/sessions/current/heart-rate", body, status=422)
    for raw in (b'{"bpm": 120, "t": NaN}', b'{"bpm": 120, "t": Infinity}', b'{"bpm": 120, "t": 1e400}'):
        r = stack.client.post("/sessions/current/heart-rate", content=raw, headers=RAW)
        assert r.status_code == 422, raw
    assert _beat(stack, 30, T0) is None and _beat(stack, 240, T0 + 1) is None  # 204, no body


def test_the_live_state_shows_the_newest_reading(stack):
    stack.post("/sessions", status=201)
    assert stack.state()["heart_rate"] is None
    stack.clock.t = T0 + 10
    _beat(stack, 128, T0 + 9.5)
    assert stack.state()["heart_rate"] == {"bpm": 128, "at": "2027-01-15T08:00:09.500Z"}


def test_a_sets_numbers_are_stored_kept_by_edits_and_outlive_a_reload(stack):
    sid = stack.post("/sessions", status=201)["session"]["id"]
    stack.post("/sessions/current/exercise", {"slug": "squat"})
    stack.clock.t = T0 + 15
    _beat(stack, 96, T0 + 15)
    stack.event(rep(T0 + 20), at=T0 + 20)  # set 1: T0 + 18 to T0 + 23
    _beat(stack, 120, T0 + 20)
    stack.event(rep(T0 + 23, count=2), at=T0 + 23)
    _beat(stack, 140, T0 + 23)
    s1 = stack.post("/sessions/current/set/end")["sets"][0]
    assert _numbers(s1) == (96, 130, 140)
    stack.event(rep(T0 + 100, set=2, count=1), at=T0 + 100)  # set 2 opens at T0 + 98
    _beat(stack, 110, T0 + 99)
    detail = stack.call("PATCH", f"/sets/{s1['id']}", {"reps": 3})  # reloads the workout from Postgres
    (one,) = [x for x in detail["blocks"][0]["sets"] if x["id"] == s1["id"]]
    assert one["reps"] == 3 and _numbers(one) == (96, 130, 140)  # an edit leaves them alone
    assert stack.state()["heart_rate"]["bpm"] == 110  # the readings outlived the reload
    stack.event(rep(T0 + 103, set=2, count=2), at=T0 + 103)
    s2 = stack.post("/sessions/current/set/end")["sets"][1]
    assert _numbers(s2) == (110, 110, 110)  # nothing in the 30 s before it: its first reading
    sets = stack.get(f"/sessions/{sid}")["blocks"][0]["sets"]
    assert [_numbers(x) for x in sets] == [(96, 130, 140), (110, 110, 110)]


def test_after_a_restart_mid_set_and_for_sets_added_later_there_are_none(db_url):
    app, vision, clock = make_stack(db_url)
    with TestClient(app) as client:
        stack = Stack(client, vision, clock, app.state.core, app)
        sid = stack.post("/sessions", status=201)["session"]["id"]
        stack.post("/sessions/current/exercise", {"slug": "squat"})
        _beat(stack, 100, T0 + 15)
        stack.event(rep(T0 + 20), at=T0 + 20)
        _beat(stack, 120, T0 + 20)
    app, vision, clock = make_stack(db_url, clock=clock)
    with TestClient(app) as client:
        stack = Stack(client, vision, clock, app.state.core, app)
        assert stack.state()["heart_rate"] is None  # core's memory went with it
        _beat(stack, 125, T0 + 21)
        stack.event(rep(T0 + 23, count=2), at=T0 + 23)
        (s,) = stack.post("/sessions/current/set/end")["sets"]
        assert _numbers(s) == (None, None, None)
        stack.post("/sessions/current/end", {"reason": "watch"})
        added = stack.post(f"/sessions/{sid}/sets", {"exercise": "deadlift", "reps": 5})
        assert _numbers(added["blocks"][1]["sets"][0]) == (None, None, None)


# the whole series after the workout (progress spec §2) -------------------------------------------------------------


def _two_squat_sets(stack):
    sid = stack.post("/sessions", status=201)["session"]["id"]
    stack.post("/sessions/current/exercise", {"slug": "squat"})
    _beat(stack, 90, T0 + 18.5)
    stack.event(rep(T0 + 20), at=T0 + 20)  # set 1: from T0 + 18
    stack.event(rep(T0 + 23, count=2), at=T0 + 23)
    stack.post("/sessions/current/set/end")
    stack.event(rep(T0 + 100, set=2, count=1), at=T0 + 100)  # set 2: from T0 + 98, no reading reached core
    stack.event(rep(T0 + 103, set=2, count=2), at=T0 + 103)
    stack.post("/sessions/current/set/end")
    return sid


def _all_numbers(detail):
    return [_numbers(s) for b in detail["blocks"] for s in b["sets"]]


def _series(stack, sid, *readings, status=200):
    body = {"readings": [{"bpm": bpm, "t": t} for bpm, t in readings]}
    return stack.call("PUT", f"/sessions/{sid}/heart-rate", body, status)


def test_the_series_fills_the_set_whose_readings_were_lost(stack):
    sid = _two_squat_sets(stack)
    assert _all_numbers(stack.get(f"/sessions/{sid}")) == [(90, 90, 90), (None, None, None)]
    stack.post("/sessions/current/end", {"reason": "watch"})
    detail = _series(stack, sid, (130, T0 + 102), (100, T0 + 19), (110, T0 + 99), (80, T0 + 90))  # any order
    assert _all_numbers(detail) == [(100, 100, 100), (80, 120, 130)]
    assert _all_numbers(_series(stack, sid, (70, T0 + 50))) == [(100, 100, 100), (80, 120, 130)]  # nothing erased


def test_the_series_leaves_the_set_in_progress_alone_and_shows_live(stack):
    sid = _two_squat_sets(stack)
    stack.event(rep(T0 + 200, set=3, count=1), at=T0 + 200)
    _series(stack, sid, (110, T0 + 99), (150, T0 + 199))
    sets = stack.state()["sets"]
    assert _numbers(sets[1]) == (110, 110, 110) and _numbers(sets[2]) == (None, None, None)


def test_a_series_needs_a_session_and_plausible_readings(stack):
    sid = _two_squat_sets(stack)
    _series(stack, "00000000-0000-0000-0000-000000000001", (100, T0), status=404)
    _series(stack, sid, (20, T0), status=422)
    _series(stack, sid, status=422)
