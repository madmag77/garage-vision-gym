"""Manual exercises in the workout state machine (manual-exercises spec §2)."""

import pytest

from gymcore.effects import SetClosed, SetDiscarded, SetOpened, VisionCommand, VisionMode
from gymcore.workout import Conflict, LastSession, PastSet, Workout

from fakes import CATALOGUE, T0, ids


def _on(slug="farmers_walk", last=None):
    w = Workout(CATALOGUE, new_id=ids())
    w.start(T0)
    fx = w.select_exercise(slug, T0 + 1, last)
    return w, fx


def _of(effects, kind):
    return [e for e in effects if isinstance(e, kind)]


def _commands(effects, name):
    return [e.command for e in effects if isinstance(e, VisionCommand) and e.command.get("command") == name]


def test_a_manual_exercise_keeps_vision_watching():
    w, fx = _on()
    assert _of(fx, VisionMode) == [VisionMode("watching", None)]
    assert w.state == "active" and w.view(T0 + 1)["exercise"]["manual"] is True


def test_start_opens_the_set_and_its_clip():
    w, _ = _on()
    w.set_weight(60.0, "watch", T0 + 5)
    fx = w.start_set(T0 + 10)
    (opened,) = _of(fx, SetOpened)
    assert opened.position == 1 and opened.t == T0 + 10 and opened.weight_kg == 60.0 and opened.weight_source == "watch"
    assert _commands(fx, "record_start") == [{"command": "record_start", "clip": f"{w.session_id}/{opened.set_id}",
                                              "t_from": T0 + 5}]  # fmt: skip
    view = w.view(T0 + 20)
    assert view["state"] == "set" and view["sets"][0]["open"] is True and view["rest_since"] is None


def test_start_needs_a_manual_exercise_and_no_open_set():
    w = Workout(CATALOGUE, new_id=ids())
    w.start(T0)
    with pytest.raises(Conflict):
        w.start_set(T0 + 1)  # no exercise chosen
    w.select_exercise("squat", T0 + 2)
    with pytest.raises(Conflict):
        w.start_set(T0 + 3)  # vision counts squats
    w.select_exercise("side_plank", T0 + 4)
    w.start_set(T0 + 5)
    with pytest.raises(Conflict):
        w.start_set(T0 + 6)


def test_a_timed_set_ends_with_its_measured_seconds_and_no_reset():
    w, _ = _on("side_plank")
    w.start_set(T0 + 10)
    fx = w.end_set(T0 + 55.4)
    (closed,) = _of(fx, SetClosed)
    assert closed.t == T0 + 55.4 and closed.duration_s == 45.0 and closed.reps == 0 and closed.distance_m is None
    assert _commands(fx, "record_stop") == [{"command": "record_stop", "clip": f"{w.session_id}/{closed.set_id}",
                                             "t_to": T0 + 57.4, "discard": False}]  # fmt: skip
    assert _commands(fx, "reset_set") == [] and not _of(fx, SetDiscarded)
    view = w.view(T0 + 60)
    assert view["state"] == "active" and view["sets"][0]["duration_s"] == 45.0 and view["rest_since"] is not None


def test_distance_and_reps_default_to_the_last_set():
    last = LastSession(T0 - 86400, (PastSet(1, 60.0, 0, None, distance_m=40.0),))
    w, _ = _on("farmers_walk", last)
    w.start_set(T0 + 10)
    (first,) = _of(w.end_set(T0 + 40), SetClosed)
    assert first.distance_m == 40.0  # from the last session
    w.today["farmers_walk"][-1].distance_m = 35.0  # as an edit would leave it after a reload
    w.start_set(T0 + 100)
    (second,) = _of(w.end_set(T0 + 130), SetClosed)
    assert second.distance_m == 35.0  # this session's last set wins
    w2, _ = _on("pullup")
    w2.start_set(T0 + 10)
    (none_yet,) = _of(w2.end_set(T0 + 30), SetClosed)
    assert none_yet.reps == 0  # nothing to go on: 0, kept as a set (the lifter types the number in)


def test_bodyweight_exercises_get_no_weight_unless_given():
    last = LastSession(T0 - 86400, (PastSet(1, 10.0, 8, None),))
    w, _ = _on("pullup", last)
    assert w.view(T0 + 2)["next"]["weight_kg"] is None
    w.set_weight(5.0, "watch", T0 + 3)
    (opened,) = _of(w.start_set(T0 + 10), SetOpened)
    assert opened.weight_kg == 5.0


def test_another_exercise_or_the_end_closes_a_manual_set_at_that_moment():
    w, _ = _on("side_plank")
    w.start_set(T0 + 10)
    (closed,) = _of(w.select_exercise("squat", T0 + 40), SetClosed)
    assert closed.duration_s == 30.0
    w.select_exercise("farmers_walk", T0 + 50)
    w.start_set(T0 + 60)
    (closed,) = _of(w.end(T0 + 80, "watch"), SetClosed)
    assert closed.t == T0 + 80


def test_a_forgotten_manual_set_closes_after_ten_minutes():
    w, _ = _on("side_plank")
    w.start_set(T0 + 10)
    assert _of(w.tick(T0 + 10 + 599), SetClosed) == []
    (closed,) = _of(w.tick(T0 + 10 + 601), SetClosed)
    assert closed.t == T0 + 610 and closed.duration_s == 600.0
