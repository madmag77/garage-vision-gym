import pytest

from gymcore.effects import (
    BlockClosed,
    BlockOpened,
    JobQueued,
    SessionClosed,
    SessionOpened,
    VisionMode,
)
from gymcore.workout import NoSession, UnknownExercise, Workout

from fakes import CATALOGUE, T0, ids


def _w():
    return Workout(CATALOGUE, new_id=ids())


def test_idle_until_started():
    w = _w()
    assert w.state == "idle"
    view = w.view(T0)
    assert view["state"] == "idle" and view["session"] is None and view["exercise"] is None and view["sets"] == []


def test_start_opens_a_session_and_turns_the_cameras_on_without_counting():
    w = _w()
    fx = w.start(T0)
    assert w.state == "watching"
    assert fx[0] == SessionOpened(w.session_id, T0) and fx[1] == VisionMode("watching", None)
    assert w.start(T0 + 5) == []  # "I'm starting my workout" twice: still the same session
    assert w.view(T0)["session"] == {"id": str(w.session_id), "started_at": "2027-01-15T08:00:00.000Z"}


def test_choosing_an_exercise_needs_a_session_and_a_known_slug():
    w = _w()
    with pytest.raises(NoSession):
        w.select_exercise("squat", T0)
    w.start(T0)
    with pytest.raises(UnknownExercise):
        w.select_exercise("zumba", T0)


def test_choosing_an_exercise_opens_a_block_and_starts_counting():
    w = _w()
    w.start(T0)
    fx = w.select_exercise("squat", T0 + 10)
    assert w.state == "active"
    assert fx == [BlockOpened(w.block.id, w.session_id, "squat", 1, T0 + 10), VisionMode("active", "squat")]
    assert w.select_exercise("squat", T0 + 11) == []  # same exercise again: nothing changes
    fx = w.select_exercise("deadlift", T0 + 20)
    first = fx[0]
    assert isinstance(first, BlockClosed) and first.t == T0 + 20
    assert fx[1] == BlockOpened(w.block.id, w.session_id, "deadlift", 2, T0 + 20)
    assert fx[2] == VisionMode("active", "deadlift")
    assert w.view(T0 + 20)["exercise"]["slug"] == "deadlift"


def test_ending_turns_vision_off_and_queues_the_analysis():
    w = _w()
    w.start(T0)
    w.select_exercise("squat", T0 + 10)
    sid, block = w.session_id, w.block.id
    fx = w.end(T0 + 100, "dashboard")
    assert fx == [
        BlockClosed(block, T0 + 100), SessionClosed(sid, T0 + 100, "dashboard", T0 + 100), VisionMode("off", None),
        JobQueued("analysis", sid),
    ]  # fmt: skip
    assert w.state == "idle"
    with pytest.raises(NoSession):
        w.end(T0 + 101, "dashboard")
