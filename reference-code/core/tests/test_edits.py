"""Corrections (manual-exercises spec §3): PATCH/DELETE /sets/{id}, POST /sessions/{id}/sets, PATCH
/exercise_blocks/{id}, on an ended session and on the one in progress."""

import uuid

import pytest

from fakes import T0, rep

pytestmark = pytest.mark.db
FINISH = "Finish the set first"


def _squats(stack, n_sets=2, at=T0):
    """A session with n_sets squat sets of 3 reps (vision's events), left open with squats current."""
    stack.post("/sessions", status=201)
    stack.post("/sessions/current/exercise", {"slug": "squat"})
    for i in range(n_sets):
        base = at + 100 * (i + 1)
        for k in range(3):
            stack.event(rep(base + 3 * k, set=i + 1, count=k + 1), at=base + 3 * k)
        stack.post("/sessions/current/set/end")
    return stack.state()["session"]["id"]


def _detail(stack, sid):
    return stack.get(f"/sessions/{sid}")


def _patch(stack, path, body, status=200):
    return stack.call("PATCH", path, body, status)


def _delete(stack, path, status=200):
    return stack.call("DELETE", path, None, status)


def test_reps_and_weight_are_corrected_on_the_workout_in_progress(stack):
    sid = _squats(stack)
    first = _detail(stack, sid)["blocks"][0]["sets"][0]
    out = _patch(stack, f"/sets/{first['id']}", {"reps": 5, "weight_kg": 100})
    s = out["blocks"][0]["sets"][0]
    assert s["reps"] == 5 and s["reps_edited"] and s["weight_kg"] == 100 and s["weight_source"] == "edit"
    live = stack.state()["sets"]
    assert live[0]["reps"] == 5 and live[0]["weight_kg"] == 100  # the workout was reloaded: clients see it at once


def test_deleting_a_set_renumbers_the_rest_and_removes_its_clip_folder(stack, tmp_path):
    stack.core.recordings_dir = tmp_path
    sid = _squats(stack, n_sets=3)
    sets = _detail(stack, sid)["blocks"][0]["sets"]
    folder = tmp_path / sid / sets[0]["id"]
    folder.mkdir(parents=True)
    (folder / "side.h264").write_bytes(b"x")
    out = _delete(stack, f"/sets/{sets[0]['id']}")
    assert [x["position"] for x in out["blocks"][0]["sets"]] == [1, 2]
    assert [x["id"] for x in out["blocks"][0]["sets"]] == [sets[1]["id"], sets[2]["id"]]
    assert not folder.exists()
    assert [x["position"] for x in stack.state()["sets"]] == [1, 2]
    for k in range(3):  # the next set is number 3 again
        stack.event(rep(T0 + 900 + 3 * k, set=4, count=k + 1), at=T0 + 900 + 3 * k)
    assert stack.state()["sets"][-1]["position"] == 3


def test_the_set_in_progress_cannot_be_changed(stack):
    sid = _squats(stack, n_sets=1)
    stack.event(rep(T0 + 500, set=2, count=1), at=T0 + 500)
    open_set = stack.state()["sets"][-1]
    assert open_set["open"]
    assert FINISH in _patch(stack, f"/sets/{open_set['id']}", {"reps": 2}, status=409)["detail"]
    assert FINISH in _delete(stack, f"/sets/{open_set['id']}", status=409)["detail"]
    block = _detail(stack, sid)["blocks"][0]
    assert FINISH in _patch(stack, f"/exercise_blocks/{block['id']}", {"exercise": "deadlift"}, status=409)["detail"]
    assert FINISH in stack.post(f"/sessions/{sid}/sets", {"exercise": "squat", "reps": 5}, status=409)["detail"]


def test_a_forgotten_exercise_is_added_after_the_workout(stack):
    sid = _squats(stack, n_sets=1)
    stack.post("/sessions/current/end", {"reason": "watch"})
    out = stack.post(f"/sessions/{sid}/sets", {"exercise": "farmers_walk", "weight_kg": 60, "distance_m": 40})
    walk = out["blocks"][1]
    assert walk["exercise_slug"] == "farmers_walk" and walk["position"] == 2 and walk["manual"]
    (s,) = walk["sets"]
    assert s["distance_m"] == 40 and s["weight_kg"] == 60 and s["weight_source"] == "edit" and s["ended_at"]
    again = stack.post(f"/sessions/{sid}/sets", {"exercise": "farmers_walk", "weight_kg": 60, "distance_m": 35})
    assert [x["position"] for x in again["blocks"][1]["sets"]] == [1, 2]  # into the same block


def test_numbers_must_fit_the_exercise(stack):
    sid = _squats(stack, n_sets=1)
    stack.post("/sessions/current/end", {"reason": "watch"})
    first = _detail(stack, sid)["blocks"][0]["sets"][0]
    assert "distance_m" in _patch(stack, f"/sets/{first['id']}", {"distance_m": 40}, status=422)["detail"]
    _patch(stack, f"/sets/{first['id']}", {"reps": -1}, status=422)
    _patch(stack, f"/sets/{first['id']}", {}, status=422)
    stack.post(f"/sessions/{sid}/sets", {"exercise": "side_plank"}, status=422)  # no seconds
    stack.post(f"/sessions/{sid}/sets", {"exercise": "curl", "reps": 10}, status=422)  # per side: reps_by_side
    out = stack.post(f"/sessions/{sid}/sets", {"exercise": "curl", "reps_by_side": {"left": 6, "right": 6}})
    assert out["blocks"][1]["sets"][0]["reps"] == 12
    stack.post(f"/sessions/{sid}/sets", {"exercise": "zumba", "reps": 1}, status=422)
    stack.post(f"/sessions/{uuid.uuid4()}/sets", {"exercise": "squat", "reps": 1}, status=404)
    _patch(stack, f"/sets/{uuid.uuid4()}", {"reps": 1}, status=404)
    _delete(stack, f"/sets/{uuid.uuid4()}", status=404)
    _patch(stack, f"/exercise_blocks/{uuid.uuid4()}", {"exercise": "squat"}, status=404)


def test_a_block_is_relabelled_only_to_an_exercise_measured_the_same_way(stack):
    sid = _squats(stack, n_sets=2)
    stack.post("/sessions/current/end", {"reason": "watch"})
    block = _detail(stack, sid)["blocks"][0]
    assert "measured" in _patch(stack, f"/exercise_blocks/{block['id']}", {"exercise": "side_plank"},
                                status=422)["detail"]  # fmt: skip
    _patch(stack, f"/exercise_blocks/{block['id']}", {"exercise": "curl"}, status=422)  # per side: counted otherwise
    out = _patch(stack, f"/exercise_blocks/{block['id']}", {"exercise": "deadlift"})
    assert out["blocks"][0]["exercise_slug"] == "deadlift" and len(out["blocks"][0]["sets"]) == 2


def test_relabelling_the_current_block_changes_what_vision_counts(stack):
    sid = _squats(stack, n_sets=1)
    stack.flush()  # vision is in squats' mode (the link sends a wanted mode only once it has sent one)
    block = _detail(stack, sid)["blocks"][0]
    _patch(stack, f"/exercise_blocks/{block['id']}", {"exercise": "deadlift"})
    stack.flush()
    assert stack.vision.modes()[-1] == ("active", "deadlift") and stack.state()["exercise"]["slug"] == "deadlift"


def test_deleting_a_blocks_last_set_removes_the_block_after_the_workout(stack):
    sid = _squats(stack, n_sets=1)
    stack.post("/sessions/current/exercise", {"slug": "deadlift"})
    for k in range(3):
        stack.event(rep(T0 + 500 + 3 * k, set=1, count=k + 1, exercise="deadlift"), at=T0 + 500 + 3 * k)
    stack.post("/sessions/current/end", {"reason": "watch"})
    blocks = _detail(stack, sid)["blocks"]
    out = _delete(stack, f"/sets/{blocks[0]['sets'][0]['id']}")
    assert [(b["exercise_slug"], b["position"]) for b in out["blocks"]] == [("deadlift", 1)]


def test_the_current_block_stays_when_its_last_set_is_deleted(stack):
    sid = _squats(stack, n_sets=1)
    (s,) = _detail(stack, sid)["blocks"][0]["sets"]
    out = _delete(stack, f"/sets/{s['id']}")
    assert out["blocks"][0]["sets"] == [] and stack.state()["exercise"]["slug"] == "squat"


def test_the_end_of_set_picker_corrects_a_manual_set(stack):
    stack.post("/sessions", status=201)
    stack.post("/sessions/current/exercise", {"slug": "farmers_walk"})
    stack.clock.t = T0 + 10
    stack.post("/sessions/current/set/start")
    stack.clock.t = T0 + 40
    (s,) = stack.post("/sessions/current/set/end")["sets"]
    _patch(stack, f"/sets/{s['id']}", {"distance_m": 45})
    assert stack.state()["sets"][0]["distance_m"] == 45
    stack.clock.t = T0 + 100
    stack.post("/sessions/current/set/start")
    stack.clock.t = T0 + 130
    assert stack.post("/sessions/current/set/end")["sets"][1]["distance_m"] == 45  # the default follows the edit
