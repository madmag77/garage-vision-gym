import pytest

from gymcore.effects import SessionClosed, SetClosed, SetDiscarded, SetOpened, SetWeight, VisionCommand, VisionMode
from gymcore.timeutil import iso
from gymcore.workout import Conflict, LastSession, NoSession, PastSet, Workout

from fakes import CATALOGUE, T0, ev, ids, rep, set_idle


def _active(slug="squat", last=None):
    w = Workout(CATALOGUE, new_id=ids())
    w.start(T0)
    w.select_exercise(slug, T0 + 1, last)
    return w


def _resets(effects):
    return [e for e in effects if isinstance(e, VisionCommand) and e.command == {"command": "reset_set"}]


def test_the_backstop_closes_a_set_12_s_after_vision_should_have():
    w = _active("bench_press")  # an exercise without a set gap of its own
    w.on_vision(ev(rep(T0 + 20, exercise="bench_press")), T0 + 20)
    assert w.tick(T0 + 39.9) == []
    fx = w.tick(T0 + 40.1)  # 8 s set gap + 12 s grace after the last rep
    assert len([e for e in fx if isinstance(e, SetClosed)]) == 1 and len(_resets(fx)) == 1
    assert w.state == "active"


def test_the_backstop_leaves_room_for_a_slow_rep():
    """Vision keeps a set open while a rep is in progress: a rep begun just before its 8 s mark may finish ~16 s
    after the previous one. The backstop must not close the set (and reset vision) in the middle of it."""
    w = _active()
    w.on_vision(ev(rep(T0 + 20)), T0 + 20)
    assert w.tick(T0 + 35) == []
    fx = w.on_vision(ev(rep(T0 + 35.5, count=2, duration=7.5)), T0 + 35.5)
    assert not [e for e in fx if isinstance(e, SetClosed | SetOpened)] and w.open_set.reps == 2


def test_one_arm_done_waits_for_the_other_arm():
    w = _active("dumbbell_row")
    w.on_vision(ev(rep(T0 + 20, exercise="dumbbell_row", side="left")), T0 + 20)
    assert w.tick(T0 + 60) == []  # walking round the bench
    fx = w.tick(T0 + 62.1)  # 30 s switch gap + 12 s grace
    assert w.state == "active" and len(_resets(fx)) == 1


def test_both_arms_done_uses_the_normal_gap():
    w = _active("curl")
    w.on_vision(ev(rep(T0 + 20, exercise="curl", side="left")), T0 + 20)
    w.on_vision(ev(rep(T0 + 22, exercise="curl", side="right", count=2)), T0 + 22)
    assert w.tick(T0 + 41.9) == [] and w.tick(T0 + 42.1) != []


def test_end_set_button():
    w = _active()
    assert w.end_set(T0 + 5) == []  # nothing open
    w.on_vision(ev(rep(T0 + 20)), T0 + 20)
    fx = w.end_set(T0 + 22)
    assert isinstance(fx[0], SetClosed) and len(_resets(fx)) == 1 and w.state == "active"
    with pytest.raises(NoSession):
        Workout(CATALOGUE).end_set(T0)


def test_end_set_racing_a_rep_vision_already_counted_makes_no_extra_set():
    w = _active()
    w.on_vision(ev(rep(T0 + 20, set=1, count=1)), T0 + 20)
    w.end_set(T0 + 21)  # End set pressed; reset_set queued
    # a rep vision counted before it applied the reset_set: same vision set number
    assert w.on_vision(ev(rep(T0 + 23, set=1, count=2)), T0 + 23) == []
    # vision applies the reset and reports it: core caused it, nothing to do
    assert w.on_vision(ev(set_idle(T0 + 23.5, set=1, count=2, reason="command")), T0 + 23.5) == []
    w.on_vision(ev(rep(T0 + 26, set=2, count=1)), T0 + 26)
    assert [(s["position"], s["reps"], s["open"]) for s in w.view(T0 + 27)["sets"]] == [(1, 1, False), (2, 1, True)]


def test_vision_reporting_cores_own_reset_is_ignored():
    w = _active()
    w.on_vision(ev(rep(T0 + 20, set=1)), T0 + 20)
    w.end_set(T0 + 22)
    w.on_vision(ev(rep(T0 + 30, set=2)), T0 + 30)
    assert w.on_vision(ev(set_idle(T0 + 30.1, set=1, count=1, reason="command")), T0 + 30.1) == []
    assert w.state == "set" and w.open_set.vision_set == 2


def test_a_weight_change_applies_to_the_set_in_progress():
    w = _active()
    w.on_vision(ev(rep(T0 + 20)), T0 + 20)
    fx = w.set_weight(102.5, "voice", T0 + 21)
    assert fx == [SetWeight(w.open_set.id, 102.5, "voice")]
    assert w.view(T0 + 21)["sets"][0]["weight_kg"] == 102.5


def test_otherwise_to_the_next_set_and_every_later_one():
    last = LastSession(T0 - 86400, (PastSet(1, 60.0, 5, None), PastSet(2, 80.0, 5, None)))
    w = _active(last=last)
    assert w.view(T0 + 2)["next"] == {"position": 1, "weight_kg": 60.0, "weight_source": "auto"}
    assert w.set_weight(65.0, "dashboard", T0 + 3) == []
    assert w.view(T0 + 3)["next"] == {"position": 1, "weight_kg": 65.0, "weight_source": "dashboard"}
    fx = w.on_vision(ev(rep(T0 + 20)), T0 + 20)
    opened = next(e for e in fx if isinstance(e, SetOpened))
    assert (opened.weight_kg, opened.weight_source) == (65.0, "dashboard")
    w.end_set(T0 + 25)
    # the given 65 stays (last session's set 2 was 80); auto-filled, so the set records "auto"
    assert w.view(T0 + 26)["next"] == {"position": 2, "weight_kg": 65.0, "weight_source": "auto"}
    assert w.view(T0 + 26)["last_session"]["sets"][1] == {"position": 2, "weight_kg": 80.0, "reps": 5,
                                                          "reps_by_side": None, "distance_m": None,
                                                          "duration_s": None}  # fmt: skip


def test_the_view_shows_the_two_sessions_before_the_last_one_newest_first():
    last = LastSession(T0 - 86400, (PastSet(1, 60.0, 5, None),))
    earlier = (LastSession(T0 - 3 * 86400, (PastSet(1, 55.0, 5, None),)),
               LastSession(T0 - 5 * 86400, (PastSet(1, 50.0, 6, None),)))  # fmt: skip
    w = Workout(CATALOGUE, new_id=ids())
    w.start(T0)
    w.select_exercise("squat", T0 + 1, last, None, earlier)
    view = w.view(T0 + 2)
    assert [x["sets"][0]["weight_kg"] for x in view["earlier_sessions"]] == [55.0, 50.0]
    assert view["earlier_sessions"][1]["started_at"] == iso(T0 - 5 * 86400)
    assert _active().view(T0 + 2)["earlier_sessions"] == []  # nothing earlier: an empty list


def test_a_given_weight_stays_until_another_is_given():
    """2026-11-26: squats said at 40, then 70: sets 3 and 4 must stay at 70, not last session's 60."""
    sets = tuple(PastSet(i + 1, kg, 5, None) for i, kg in enumerate([40.0, 50.0, 60.0, 60.0]))
    w = _active(last=LastSession(T0 - 86400, sets))
    weights, t = [], T0 + 10
    for n, said in enumerate([40.0, 70.0, None, None, 80.0, None], start=1):
        if said is not None:
            w.set_weight(said, "voice", t)
        fx = w.on_vision(ev(rep(t + 10, set=n)), t + 10)
        opened = next(e for e in fx if isinstance(e, SetOpened))
        weights.append((opened.weight_kg, opened.weight_source))
        w.end_set(t + 15)
        t += 30
    assert weights == [(40.0, "voice"), (70.0, "voice"), (70.0, "auto"), (70.0, "auto"), (80.0, "voice"),
                       (80.0, "auto")]  # fmt: skip


def test_an_edited_weight_stays_too():
    sets = (PastSet(1, 60.0, 5, None), PastSet(2, 80.0, 5, None), PastSet(3, 80.0, 5, None))
    w = _active(last=LastSession(T0 - 86400, sets))
    w.on_vision(ev(rep(T0 + 20)), T0 + 20)
    w.set_weight(62.5, "edit", T0 + 21)  # corrected while the set is open
    w.end_set(T0 + 25)
    assert w.view(T0 + 26)["next"] == {"position": 2, "weight_kg": 62.5, "weight_source": "auto"}


def test_a_given_weight_stays_in_a_later_block_of_the_exercise():
    w = _active(last=LastSession(T0 - 86400, (PastSet(1, 60.0, 5, None), PastSet(2, 80.0, 5, None))))
    w.set_weight(70.0, "voice", T0 + 5)
    w.on_vision(ev(rep(T0 + 20)), T0 + 20)
    w.end_set(T0 + 25)
    w.select_exercise("curl", T0 + 30)
    w.select_exercise("squat", T0 + 60, w.last_session)
    assert w.view(T0 + 61)["next"] == {"position": 2, "weight_kg": 70.0, "weight_source": "auto"}


def test_weights_are_checked():
    w = _active()
    with pytest.raises(ValueError):
        w.set_weight(-1.0, "dashboard", T0)
    with pytest.raises(ValueError):
        w.set_weight(501.0, "dashboard", T0)


def test_a_weight_needs_an_exercise():
    w = Workout(CATALOGUE, new_id=ids())
    w.start(T0)
    with pytest.raises(Conflict):
        w.set_weight(60.0, "voice", T0 + 1)


def test_a_waiting_weight_stays_with_its_exercise():
    w = _active("squat")
    w.set_weight(100.0, "dashboard", T0 + 5)
    w.select_exercise("curl", T0 + 10)
    assert w.view(T0 + 11)["next"] == {"position": 1, "weight_kg": None, "weight_source": "auto"}


def test_a_discarded_partial_set_gives_its_weight_back():
    last = LastSession(T0 - 86400, (PastSet(1, 60.0, 5, None),))
    w = _active(last=last)
    w.set_weight(100.0, "dashboard", T0 + 5)  # dialled in before loading the plates
    w.on_vision(ev(rep(T0 + 20, partial=True, count=0)), T0 + 20)  # bending down to load them
    fx = w.on_vision(ev(set_idle(T0 + 28)), T0 + 28)
    assert len([e for e in fx if isinstance(e, SetDiscarded)]) == 1
    assert w.view(T0 + 29)["next"] == {"position": 1, "weight_kg": 100.0, "weight_source": "dashboard"}
    fx = w.on_vision(ev(rep(T0 + 60, set=2)), T0 + 60)
    opened = next(e for e in fx if isinstance(e, SetOpened))
    assert (opened.position, opened.weight_kg, opened.weight_source) == (1, 100.0, "dashboard")


def test_a_discarded_partial_set_leaves_the_rest_timer_running():
    w = _active()
    w.on_vision(ev(rep(T0 + 20, count=1)), T0 + 20)
    w.on_vision(ev(set_idle(T0 + 28, count=1)), T0 + 28)
    assert w.view(T0 + 29)["rest_since"] == iso(T0 + 20)
    w.on_vision(ev(rep(T0 + 60, set=2, count=0, partial=True)), T0 + 60)  # bending down to load plates
    assert w.view(T0 + 61)["rest_since"] is None  # a set may be starting
    w.on_vision(ev(set_idle(T0 + 68, set=2)), T0 + 68)
    assert w.view(T0 + 69)["rest_since"] == iso(T0 + 20)  # it was not one: still resting since set 1


def test_set_numbers_count_across_blocks_of_the_same_exercise_today():
    last = LastSession(T0 - 86400, (PastSet(1, 60.0, 5, None), PastSet(2, 80.0, 5, None)))
    w = _active(last=last)
    w.on_vision(ev(rep(T0 + 20)), T0 + 20)
    w.end_set(T0 + 22)
    w.select_exercise("deadlift", T0 + 30)
    w.select_exercise("squat", T0 + 60, last)
    view = w.view(T0 + 61)
    assert view["next"] == {"position": 2, "weight_kg": 80.0, "weight_source": "auto"}  # squat set 2 of today
    assert [(s["position"], s["open"]) for s in view["sets"]] == [(1, False)]  # set 1, from the first squat block
    fx = w.on_vision(ev(rep(T0 + 70)), T0 + 70)
    assert next(e for e in fx if isinstance(e, SetOpened)).position == 2


def test_twenty_minutes_without_activity_ends_the_session_at_the_last_activity():
    w = _active()
    w.on_vision(ev(rep(T0 + 20)), T0 + 20.1)
    w.tick(T0 + 48)  # backstop closes the set
    assert w.tick(T0 + 20.1 + 1199) == []
    fx = w.tick(T0 + 20.1 + 1201)
    closed = next(e for e in fx if isinstance(e, SessionClosed))
    assert closed.reason == "timeout" and closed.t == T0 + 20.1
    assert VisionMode("off", None) in fx and w.state == "idle"


def test_camera_events_are_not_activity():
    w = _active()
    w.on_vision(ev({"type": "camera", "t": T0 + 600, "camera": "front", "status": "ok"}), T0 + 600)
    assert w.last_activity == T0 + 1


def test_the_backstop_waits_for_an_exercises_own_set_gap():
    """exercises.yaml's set_gap_seconds (deadlift: 15 s) replaces the 8 s set gap, for vision and the backstop."""
    assert CATALOGUE["deadlift"].set_gap_s == 15.0 and CATALOGUE["bench_press"].set_gap_s is None
    w = _active("deadlift")
    w.on_vision(ev(rep(T0 + 20, exercise="deadlift")), T0 + 20)
    assert w.tick(T0 + 46.9) == []
    fx = w.tick(T0 + 47.1)  # 15 s set gap + 12 s grace after the last rep
    assert len([e for e in fx if isinstance(e, SetClosed)]) == 1 and len(_resets(fx)) == 1
