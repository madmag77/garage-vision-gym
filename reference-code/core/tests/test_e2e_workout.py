import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from gymcore.models import JobRow
from gymcore.timeutil import iso

from conftest import AUTH, Stack, make_stack
from fakes import T0, FakeVision, recording, rep, set_idle

pytestmark = pytest.mark.db


def _reps(stack, times, **kwargs):
    for i, t in enumerate(times):
        stack.event(rep(t, count=i + 1, **kwargs), at=t + 0.05)


def _side_reps(stack, exercise, sides_and_times, counts, set=1):
    """Per-side rep events; `counts` carries vision's running count_by_side across calls."""
    for side, t in sides_and_times:
        counts[side] += 1
        stack.event(rep(t, exercise=exercise, set=set, side=side, by_side=dict(counts),
                        count=sum(counts.values())), at=t + 0.05)  # fmt: skip


async def _jobs(db):
    async with db.sessions() as s:
        return [(j.kind, j.status) for j in (await s.scalars(select(JobRow))).all()]


def test_a_whole_workout(stack):
    v = stack.vision
    # start: cameras on, nothing counted yet
    view = stack.post("/sessions", status=201)
    sid = view["session"]["id"]
    stack.flush()
    assert view["state"] == "watching" and v.modes() == [("watching", None)]

    # squat, 100 kg from the dashboard
    stack.clock.t = T0 + 5
    view = stack.post("/sessions/current/exercise", {"slug": "squat"})
    assert view["state"] == "active" and view["next"] == {"position": 1, "weight_kg": None, "weight_source": "auto"}
    view = stack.post("/sessions/current/weight", {"kg": 100})
    assert view["next"]["weight_kg"] == 100.0

    # set 1: five reps; vision ends the set
    _reps(stack, [T0 + 20, T0 + 24, T0 + 28, T0 + 32, T0 + 36])
    view = stack.state()
    set1 = view["sets"][0]["id"]
    assert view["state"] == "set" and view["sets"][0]["reps"] == 5 and view["last_rep_t"] == T0 + 36
    stack.event(set_idle(T0 + 44, count=5), at=T0 + 44)
    view = stack.state()
    assert view["state"] == "active" and view["sets"][0]["open"] is False
    assert view["rest_since"] == iso(T0 + 36)
    assert view["next"] == {"position": 2, "weight_kg": 100.0, "weight_source": "auto"}
    stack.flush()
    clip1 = f"{sid}/{set1}"
    assert v.of("record_start") == [{"command": "record_start", "clip": clip1, "t_from": T0 + 13.0}]
    assert v.of("record_stop") == [{"command": "record_stop", "clip": clip1, "t_to": T0 + 38.0, "discard": False}]
    for camera in ("side", "front"):
        stack.event(recording(clip1, camera, t_start=T0 + 13, t_end=T0 + 38), at=T0 + 90)

    # set 2 at 102.5 kg (by voice); vision misses the end, core's backstop closes it 27 s after the last rep (the
    # squat's 15 s set gap + 12 s)
    stack.post("/sessions/current/weight", {"kg": 102.5, "source": "voice"})
    _reps(stack, [T0 + 100, T0 + 104, T0 + 108], set=2)
    stack.event(rep(T0 + 108, set=2, count=3), at=T0 + 110)  # vision's sender resends the last one: counted once
    stack.tick(T0 + 134.9)
    assert stack.state()["state"] == "set" and stack.state()["sets"][1]["reps"] == 3
    stack.tick(T0 + 135.5)
    assert stack.state()["state"] == "active"
    stack.flush()
    assert v.of("reset_set") == [{"command": "reset_set"}]

    # set 3 (vision's set 3 after the reset) ended with the End set button; weight repeats today's last
    _reps(stack, [T0 + 150, T0 + 154], set=3)
    view = stack.post("/sessions/current/set/end")
    assert [(s["reps"], s["weight_kg"], s["weight_source"]) for s in view["sets"]] == [
        (5, 100.0, "dashboard"), (3, 102.5, "voice"), (2, 102.5, "auto"),
    ]  # fmt: skip
    stack.flush()
    assert len(v.of("reset_set")) == 2
    stack.event(set_idle(T0 + 155, set=3, count=2, reason="command"), at=T0 + 155)  # vision confirms core's reset
    assert len(stack.state()["sets"]) == 3

    # deadlift: bending down to load plates gives a partial, which is discarded; a late squat event is ignored
    stack.clock.t = T0 + 200
    view = stack.post("/sessions/current/exercise", {"slug": "deadlift"})
    assert view["exercise"]["slug"] == "deadlift" and view["sets"] == [] and view["next"]["weight_kg"] is None
    stack.event(rep(T0 + 210, exercise="deadlift", partial=True), at=T0 + 210.05)
    assert stack.state()["sets"][0]["partial_reps"] == 1
    stack.event(set_idle(T0 + 218, exercise="deadlift"), at=T0 + 218)
    assert stack.state()["sets"] == []
    stack.event(rep(T0 + 219, exercise="squat"), at=T0 + 219.05)
    assert stack.state()["sets"] == []
    stack.flush()
    assert v.modes()[-1] == ("active", "deadlift") and v.of("record_stop")[-1]["discard"] is True
    _reps(stack, [T0 + 230, T0 + 236], exercise="deadlift", set=2)
    stack.event(set_idle(T0 + 244, exercise="deadlift", set=2, count=2), at=T0 + 244)
    assert [(s["position"], s["reps"]) for s in stack.state()["sets"]] == [(1, 2)]

    # one-arm row: left arm, a 20 s walk round the bench, right arm, one set
    stack.clock.t = T0 + 300
    stack.post("/sessions/current/exercise", {"slug": "dumbbell_row"})
    counts = {"left": 0, "right": 0}
    _side_reps(stack, "dumbbell_row", [("left", T0 + 310), ("left", T0 + 313), ("left", T0 + 316)], counts)
    stack.tick(T0 + 336)
    assert stack.state()["state"] == "set"  # one arm done: the backstop waits 42 s
    _side_reps(stack, "dumbbell_row", [("right", T0 + 337), ("right", T0 + 340), ("right", T0 + 343)], counts)
    stack.event(set_idle(T0 + 351, exercise="dumbbell_row", count=6), at=T0 + 351)
    row = stack.state()["sets"][0]
    assert row["reps"] == 6 and row["reps_by_side"] == {"left": 3, "right": 3} and row["open"] is False

    # alternating curls, still going when the workout ends
    stack.clock.t = T0 + 400
    stack.post("/sessions/current/exercise", {"slug": "curl"})
    _side_reps(
        stack,
        "curl",
        [("left", T0 + 410), ("right", T0 + 412), ("left", T0 + 414), ("right", T0 + 416)],
        {"left": 0, "right": 0},
    )
    curl = stack.state()["sets"][0]
    assert curl["reps_by_side"] == {"left": 2, "right": 2} and curl["open"] is True
    stack.clock.t = T0 + 420
    view = stack.post("/sessions/current/end", {"reason": "dashboard"})
    assert view["state"] == "idle"
    stack.flush()
    assert v.commands[-2] == {"command": "record_stop", "clip": f"{sid}/{curl['id']}", "t_to": T0 + 418.0,
                              "discard": False}  # fmt: skip
    assert v.commands[-1] == {"mode": "off"}  # the clip is stopped before the cameras go off

    # what was stored
    (listed,) = stack.get("/sessions")
    assert listed["status"] == "ended" and listed["ended_reason"] == "dashboard"
    assert listed["exercises"] == ["squat", "deadlift", "dumbbell_row", "curl"] and listed["sets"] == 6
    d = stack.get(f"/sessions/{sid}")
    assert d["ended_at"] == iso(T0 + 420)
    squat, deadlift, row, curl = d["blocks"]
    assert [(s["reps"], s["weight_kg"]) for s in squat["sets"]] == [(5, 100.0), (3, 102.5), (2, 102.5)]
    assert [r["position"] for r in squat["sets"][0]["rep_details"]] == [1, 2, 3, 4, 5]
    assert [(r["camera"], r["path"]) for r in squat["sets"][0]["recordings"]] == [
        ("front", f"{clip1}/front.h264"), ("side", f"{clip1}/side.h264"),
    ]  # fmt: skip
    assert [r["position"] for r in deadlift["sets"][0]["rep_details"]] == [1, 2]
    assert row["per_side"] and row["sets"][0]["reps_by_side"] == {"left": 3, "right": 3}
    assert [r["side"] for r in row["sets"][0]["rep_details"]] == ["left"] * 3 + ["right"] * 3
    assert curl["sets"][0]["reps_by_side"] == {"left": 2, "right": 2} and curl["sets"][0]["ended_at"] == iso(T0 + 416)
    assert stack.client.portal.call(_jobs, stack.core.db) == [("analysis", "queued")]

    # the next workout: squat weights come from this one
    stack.clock.t = T0 + 86400
    stack.post("/sessions", status=201)
    view = stack.post("/sessions/current/exercise", {"slug": "squat"})
    assert view["next"] == {"position": 1, "weight_kg": 100.0, "weight_source": "auto"}
    assert [s["weight_kg"] for s in view["last_session"]["sets"]] == [100.0, 102.5, 102.5]


def test_twenty_idle_minutes_end_the_workout_at_its_last_activity(stack):
    sid = stack.post("/sessions", status=201)["session"]["id"]
    stack.post("/sessions/current/exercise", {"slug": "squat"})
    stack.event(rep(T0 + 10), at=T0 + 10.05)
    stack.tick(T0 + 10.05 + 1199)
    assert stack.state()["state"] == "active"  # the backstop closed the set; the session is still open
    stack.tick(T0 + 10.05 + 1201)
    assert stack.state()["state"] == "idle"
    d = stack.get(f"/sessions/{sid}")
    assert d["ended_reason"] == "timeout" and d["ended_at"] == iso(T0 + 10.05)
    assert d["blocks"][0]["sets"][0]["reps"] == 1
    stack.flush()
    assert stack.vision.modes()[-1] == ("off", None)


def test_a_core_restart_mid_set_loses_nothing(stack, db_url):
    stack.post("/sessions", status=201)
    stack.post("/sessions/current/exercise", {"slug": "squat"})
    _reps(stack, [T0 + 10, T0 + 14])
    stack.flush()
    sent = list(stack.vision.commands)  # vision is active/squat, counting set 1, and keeps running
    app, vision, _ = make_stack(db_url, clock=stack.clock, vision=stack.vision)
    with TestClient(app) as client:
        view = client.get("/sessions/current", headers=AUTH).json()
        assert view["state"] == "set" and view["sets"][0]["reps"] == 2
        client.portal.call(app.state.core.link.flush)
        client.portal.call(app.state.core.link.check)
        # the mode is not sent again (vision's set goes on); the set's record_start is, as a crash may have lost it
        clip = f"{view['session']['id']}/{view['sets'][0]['id']}"
        assert vision.commands == [*sent, {"command": "record_start", "clip": clip, "t_from": T0 + 3.0}]
        stack.clock.t = T0 + 18.05
        r = client.post("/internal/vision/events", json=rep(T0 + 18, count=3), headers=AUTH)
        assert r.status_code == 204
        view = client.get("/sessions/current", headers=AUTH).json()
        assert [(s["position"], s["reps"], s["open"]) for s in view["sets"]] == [(1, 3, True)]


def _restart(stack, db_url):
    """Start a second core on the same database, vision and clock (core restarted; vision kept running)."""
    app, _, _ = make_stack(db_url, clock=stack.clock, vision=stack.vision)
    return app


def _sets_of(client):
    view = client.get("/sessions/current", headers=AUTH).json()
    return [(s["position"], s["reps"], s["open"]) for s in view["sets"]]


def _send(client, clock, data, at):
    clock.t = at
    assert client.post("/internal/vision/events", json=data, headers=AUTH).status_code == 204


def test_after_a_restart_mid_set_visions_set_numbers_still_count(stack, db_url):
    stack.post("/sessions", status=201)
    stack.post("/sessions/current/exercise", {"slug": "squat"})
    _reps(stack, [T0 + 10, T0 + 14])
    app = _restart(stack, db_url)
    with TestClient(app) as client:
        clock = stack.clock
        _send(client, clock, rep(T0 + 14, count=2), T0 + 16)  # its answer was lost in the restart: sent again
        assert _sets_of(client) == [(1, 2, True)]
        _send(client, clock, set_idle(T0 + 22, count=2), T0 + 22.05)  # vision ends set 1
        _send(client, clock, rep(T0 + 30, set=2, count=1), T0 + 30.05)  # within 20 s of set 1's last rep
        assert _sets_of(client) == [(1, 2, False), (2, 1, True)]


def test_after_a_long_restart_the_backstop_lets_visions_queued_events_in_first(stack, db_url):
    stack.post("/sessions", status=201)
    stack.post("/sessions/current/exercise", {"slug": "squat"})
    _reps(stack, [T0 + 10, T0 + 14])
    stack.flush()
    stack.clock.t = T0 + 80  # core was down for a minute: vision ended set 1 and is three reps into set 2
    app = _restart(stack, db_url)
    with TestClient(app) as client:
        client.portal.call(app.state.core.tick)  # the first tick comes before vision's queued events
        _send(client, stack.clock, set_idle(T0 + 22, count=2), T0 + 80.1)
        for i in range(1, 4):
            _send(client, stack.clock, rep(T0 + 60 + 2 * i, set=2, count=i), T0 + 80.2)
        stack.clock.t = T0 + 81
        client.portal.call(app.state.core.tick)
        client.portal.call(app.state.core.link.flush)
        assert _sets_of(client) == [(1, 2, False), (2, 3, True)]
        assert stack.vision.of("reset_set") == []


def test_reps_after_vision_restarted_mid_set_are_counted(stack):
    stack.post("/sessions", status=201)
    stack.post("/sessions/current/exercise", {"slug": "squat"})
    _reps(stack, [T0 + 10, T0 + 12, T0 + 14])
    stack.event({"type": "mode", "t": T0 + 16, "mode": "active", "exercise": "squat"}, at=T0 + 16.05)
    _reps(stack, [T0 + 18, T0 + 20])  # vision's new counter: set 1, counts 1 and 2 again
    assert [(s["position"], s["reps"]) for s in stack.state()["sets"]] == [(1, 5)]


def test_vision_restarting_mid_set_gives_the_set_a_second_clip_part(stack):
    v = stack.vision
    sid = stack.post("/sessions", status=201)["session"]["id"]
    stack.post("/sessions/current/exercise", {"slug": "squat"})
    _reps(stack, [T0 + 20, T0 + 24])
    set1 = stack.state()["sets"][0]["id"]
    clip = f"{sid}/{set1}"
    stack.flush()
    start = {"command": "record_start", "clip": clip, "t_from": T0 + 13.0}
    assert v.of("record_start") == [start]
    # vision restarts: the old process saves part 1 as it stops; the new one, put back in active/squat by core's
    # link, reports its mode, and core asks it for the set's clip again
    stack.event(recording(clip, "side", t_start=T0 + 13, t_end=T0 + 25), at=T0 + 26)
    stack.event({"type": "mode", "t": T0 + 40, "mode": "active", "exercise": "squat"}, at=T0 + 40)
    stack.flush()
    assert v.of("record_start") == [start, start]
    _reps(stack, [T0 + 44, T0 + 48])  # vision's new counter: set 1 again, counts from 1
    assert stack.state()["sets"][0]["reps"] == 4
    stack.post("/sessions/current/set/end")
    stack.event(recording(clip, "side", t_start=T0 + 41, t_end=T0 + 50, part=2), at=T0 + 100)
    recs = stack.get(f"/sessions/{sid}")["blocks"][0]["sets"][0]["recordings"]
    assert [(r["camera"], r["part"], r["path"]) for r in recs] == [
        ("side", 1, f"{clip}/side.h264"), ("side", 2, f"{clip}/side-p2.h264"),
    ]  # fmt: skip


def test_an_empty_clip_part_after_a_vision_restart_leaves_the_stored_part(stack):
    """Vision restarted mid-set, then the set ended before its new process wrote a keyframe: its event is "empty", for
    part 2 (the part it would have been). Core stores nothing for it, and part 1's row stays as it was."""
    sid = stack.post("/sessions", status=201)["session"]["id"]
    stack.post("/sessions/current/exercise", {"slug": "squat"})
    _reps(stack, [T0 + 20, T0 + 24])
    clip = f"{sid}/{stack.state()['sets'][0]['id']}"
    stack.event(recording(clip, "side", t_start=T0 + 13, t_end=T0 + 25), at=T0 + 26)
    stack.event({"type": "mode", "t": T0 + 40, "mode": "active", "exercise": "squat"}, at=T0 + 40)
    stack.post("/sessions/current/set/end")
    for part in (2, 1):  # 1: what a vision before this fix sent
        stack.event(recording(clip, "side", status="empty", part=part), at=T0 + 100)
    recs = stack.get(f"/sessions/{sid}")["blocks"][0]["sets"][0]["recordings"]
    assert [(r["camera"], r["part"], r["path"]) for r in recs] == [("side", 1, f"{clip}/side.h264")]


def test_core_and_vision_both_restarting_mid_set_still_records_the_rest_of_the_set(db_url):
    app, vision, clock = make_stack(db_url)
    with TestClient(app) as client:
        s = Stack(client, vision, clock, app.state.core, app)
        sid = s.post("/sessions", status=201)["session"]["id"]
        s.post("/sessions/current/exercise", {"slug": "squat"})
        _reps(s, [T0 + 20, T0 + 24])
        clip = f"{sid}/{s.state()['sets'][0]['id']}"
    restarted = FakeVision()  # vision came back in --mode off: it answers record_start "cameras are off"
    app, _, _ = make_stack(db_url, clock, restarted)
    with TestClient(app) as client:
        s = Stack(client, restarted, clock, app.state.core, app)
        s.flush()  # the restored set's record_start (vision, still off, answers "cameras are off")
        s.client.portal.call(s.core.link.check)  # vision is off, core wants active/squat: the mode goes out
        assert restarted.modes() == [("active", "squat")]
        s.event({"type": "mode", "t": T0 + 60, "mode": "active", "exercise": "squat"}, at=T0 + 60)
        s.flush()
        starts = restarted.of("record_start")
        assert starts[-1] == {"command": "record_start", "clip": clip, "t_from": T0 + 13.0}
        assert [c.get("mode") or c["command"] for c in restarted.commands][-2:] == ["active", "record_start"]
