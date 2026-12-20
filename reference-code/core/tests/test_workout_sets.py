import logging
import uuid

from gymcore.effects import (
    Notice,
    RecordingSaved,
    RepAdded,
    SetClosed,
    SetDiscarded,
    SetOpened,
    SetVisionReset,
    VisionCommand,
)
from gymcore.workout import Workout

from fakes import CATALOGUE, T0, ev, ids, recording, rejected, rep, set_idle


def _active(slug="squat"):
    w = Workout(CATALOGUE, new_id=ids())
    w.start(T0)
    w.select_exercise(slug, T0 + 1)
    return w


def _of(effects, kind):
    return [e for e in effects if isinstance(e, kind)]


def _commands(effects, name):
    return [e.command for e in effects if isinstance(e, VisionCommand) and e.command.get("command") == name]


def test_the_first_rep_opens_a_set_and_starts_recording_5_s_before_it():
    w = _active()
    fx = w.on_vision(ev(rep(T0 + 20, count=1)), T0 + 20.05)
    assert w.state == "set"
    (opened,) = _of(fx, SetOpened)
    assert opened.position == 1 and opened.t == T0 + 18 and opened.weight_kg is None and opened.weight_source == "auto"
    (start,) = _commands(fx, "record_start")
    assert start == {"command": "record_start", "clip": f"{w.session_id}/{opened.set_id}", "t_from": T0 + 13}
    (added,) = _of(fx, RepAdded)
    assert added.position == 1 and added.set_reps == 1 and added.side == "right" and not added.partial
    assert w.last_rep_t == T0 + 20


def test_reps_add_up_and_partials_are_kept_apart():
    w = _active()
    for i in range(3):
        w.on_vision(ev(rep(T0 + 20 + 3 * i, count=i + 1)), T0 + 20 + 3 * i)
    fx = w.on_vision(ev(rep(T0 + 30, count=3, partial=True)), T0 + 30)
    (added,) = _of(fx, RepAdded)
    assert added.position == 4 and added.partial and added.set_reps == 3 and added.set_partial == 1
    view = w.view(T0 + 30)
    assert view["state"] == "set" and view["sets"][0]["reps"] == 3 and view["sets"][0]["partial_reps"] == 1
    assert view["sets"][0]["open"] is True and view["next"] is None


def test_vision_ending_the_set_closes_it_and_stops_the_recording_2_s_after_the_last_rep():
    w = _active()
    w.on_vision(ev(rep(T0 + 20)), T0 + 20)
    w.on_vision(ev(rep(T0 + 23, count=2)), T0 + 23)
    assert w.on_vision(ev(set_idle(T0 + 31, set=2)), T0 + 31) == []  # not this set
    fx = w.on_vision(ev(set_idle(T0 + 31, set=1, count=2)), T0 + 31)
    (closed,) = _of(fx, SetClosed)
    assert closed.t == T0 + 23 and closed.reps == 2 and closed.reps_by_side is None
    (stop,) = _commands(fx, "record_stop")
    assert stop["t_to"] == T0 + 25 and stop["discard"] is False and stop["clip"].endswith(str(closed.set_id))
    assert _commands(fx, "reset_set") == []  # vision ended it itself
    assert w.state == "active" and w.rest_since == T0 + 23
    view = w.view(T0 + 40)
    assert view["rest_since"] == "2027-01-15T08:00:23.000Z" and view["next"]["position"] == 2


def test_a_resent_rep_event_is_counted_once():
    """Vision's sender resends an event it got no answer for (a 2 s timeout while core was busy)."""
    w = _active()
    e = ev(rep(T0 + 20, count=1))
    w.on_vision(e, T0 + 20)
    assert w.on_vision(e, T0 + 22) == []
    assert (w.open_set.reps, w.open_set.n_events) == (1, 1)
    w.on_vision(ev(rep(T0 + 24, count=1, partial=True, partial_count=1)), T0 + 24)  # a partial: partial_count rises
    w.on_vision(ev(rep(T0 + 27, count=2, partial_count=1)), T0 + 27)
    assert (w.open_set.reps, w.open_set.partial_reps, w.open_set.n_events) == (2, 1, 3)


def test_a_new_vision_set_number_closes_the_open_set_and_opens_the_next():
    w = _active()
    w.on_vision(ev(rep(T0 + 20, set=1)), T0 + 20)
    fx = w.on_vision(ev(rep(T0 + 60, set=2)), T0 + 60)
    assert [type(e) for e in fx if not isinstance(e, VisionCommand)] == [SetClosed, SetOpened, RepAdded]
    assert _of(fx, SetOpened)[0].position == 2 and _commands(fx, "reset_set") == []


def _mode(t, exercise="squat"):
    return ev({"type": "mode", "t": t, "mode": "active", "exercise": exercise})


def test_after_vision_restarts_its_new_set_numbers_are_not_taken_for_resends():
    w = _active()
    for i in range(1, 6):
        w.on_vision(ev(rep(T0 + 18 + 2 * i, set=1, count=i)), T0 + 18 + 2 * i)
    fx = w.on_vision(_mode(T0 + 35), T0 + 35)  # vision restarted; core's link sent active/squat again
    # the reset is stored (a reload must not bring the old counts back), and the set's clip goes on in a new part:
    # the old vision process saved what it had when it stopped
    assert fx == [SetVisionReset(w.open_set.id),
                  VisionCommand({"command": "record_start", "clip": w.open_set.clip, "t_from": T0 + 13.0})]  # fmt: skip
    fx = []
    for i in range(1, 4):  # vision's new counter starts at set 1 again
        fx += w.on_vision(ev(rep(T0 + 36 + 2 * i, set=1, count=i)), T0 + 36 + 2 * i)
    assert len(_of(fx, RepAdded)) == 3 and w.open_set.reps == 8


def test_after_vision_restarts_its_set_1_is_not_taken_for_the_set_core_just_ended():
    w = _active()
    w.on_vision(ev(rep(T0 + 20, set=1, count=1)), T0 + 20)
    w.end_set(T0 + 21)
    w.on_vision(_mode(T0 + 22), T0 + 22)
    fx = w.on_vision(ev(rep(T0 + 24, set=1, count=1)), T0 + 24)
    assert len(_of(fx, SetOpened)) == 1 and w.open_set.position == 2


def test_an_all_partial_set_is_discarded_and_does_not_use_up_a_set_number():
    w = _active()
    w.on_vision(ev(rep(T0 + 20, partial=True, count=0)), T0 + 20)
    fx = w.on_vision(ev(set_idle(T0 + 28)), T0 + 28)
    assert len(_of(fx, SetDiscarded)) == 1 and _of(fx, SetClosed) == []
    assert _commands(fx, "record_stop")[0]["discard"] is True
    fx = w.on_vision(ev(rep(T0 + 60, set=2)), T0 + 60)
    assert _of(fx, SetOpened)[0].position == 1 and w.rest_since is None


def test_events_for_another_exercise_or_before_an_exercise_are_ignored():
    w = Workout(CATALOGUE, new_id=ids())
    w.start(T0)
    assert w.on_vision(ev(rep(T0 + 5)), T0 + 5) == []  # watching: no exercise chosen
    w.select_exercise("deadlift", T0 + 6)
    assert w.on_vision(ev(rep(T0 + 7, exercise="squat")), T0 + 7) == []  # late event from the last exercise
    assert w.state == "active"


def test_changing_exercise_closes_the_open_set_without_a_reset():
    w = _active()
    w.on_vision(ev(rep(T0 + 20)), T0 + 20)
    fx = w.select_exercise("deadlift", T0 + 30)
    assert len(_of(fx, SetClosed)) == 1 and len(_commands(fx, "record_stop")) == 1 and _commands(fx, "reset_set") == []


def test_a_one_arm_row_counts_each_arm_in_one_set():
    w = _active("dumbbell_row")
    t = T0 + 20
    for i in range(3):
        w.on_vision(ev(rep(t + 3 * i, exercise="dumbbell_row", side="left", count=i + 1)), t + 3 * i)
    for i in range(3):  # walked round the bench: same vision set, the other arm
        w.on_vision(ev(rep(t + 40 + 3 * i, exercise="dumbbell_row", side="right", count=4 + i)), t + 40 + 3 * i)
    fx = w.on_vision(ev(set_idle(t + 80, exercise="dumbbell_row", count=6)), t + 80)
    (closed,) = _of(fx, SetClosed)
    assert closed.reps == 6 and closed.reps_by_side == {"left": 3, "right": 3}


def test_alternating_curls_count_each_arm_in_one_set():
    w = _active("curl")
    for i, side in enumerate(["left", "right", "left", "right", "left"]):
        fx = w.on_vision(ev(rep(T0 + 20 + 2 * i, exercise="curl", side=side, count=i + 1)), T0 + 20 + 2 * i)
    assert _of(fx, RepAdded)[0].set_by_side == {"left": 3, "right": 2}
    assert w.view(T0 + 30)["sets"][0]["reps_by_side"] == {"left": 3, "right": 2}


def test_a_rejected_rep_becomes_a_notice():
    w = _active()
    fx = w.on_vision(ev(rejected(T0 + 20)), T0 + 20)
    assert fx == [Notice("Not counted: bar drifted")]
    assert w.view(T0 + 21)["notice"] == {"text": "Not counted: bar drifted", "at": "2027-01-15T08:00:20.000Z"}


def test_a_posture_rejection_is_silent():
    """Standing arm movements (picking up, switching dumbbells) are ignored without a word; other codes still notice."""
    w = _active("dumbbell_row")
    reason = "torso 5° from vertical (needs ≥ 30°): not a dumbbell row"
    assert w.on_vision(ev(rejected(T0 + 20, exercise="dumbbell_row", reason=reason, code="posture")), T0 + 20) == []
    assert w.view(T0 + 21)["notice"] is None
    fx = w.on_vision(ev(rejected(T0 + 22, exercise="dumbbell_row", code="bar_drift")), T0 + 22)
    assert fx == [Notice("Not counted: bar drifted")]


def test_saved_recordings_are_recorded_against_their_set():
    w = _active()
    set_id = uuid.UUID(int=99)
    fx = w.on_vision(ev(recording(f"{uuid.UUID(int=1)}/{set_id}", "front")), T0 + 100)
    assert fx == [RecordingSaved(set_id, "front", f"{uuid.UUID(int=1)}/{set_id}/front.h264", T0, T0 + 20, 1)]
    fx = w.on_vision(ev(recording(f"{uuid.UUID(int=1)}/{set_id}", "front", part=2)), T0 + 100)
    assert fx == [RecordingSaved(set_id, "front", f"{uuid.UUID(int=1)}/{set_id}/front-p2.h264", T0, T0 + 20, 2)]
    assert w.on_vision(ev(recording(f"x/{set_id}", "side", status="discarded")), T0 + 100) == []
    assert w.on_vision(ev(recording("not-a-set", "side")), T0 + 100) == []


def test_a_mode_event_with_no_set_open_or_with_the_cameras_off_asks_for_no_clip():
    w = _active()
    assert w.on_vision(_mode(T0 + 10), T0 + 10) == []
    w.on_vision(ev(rep(T0 + 20)), T0 + 20)
    assert w.on_vision(ev({"type": "mode", "t": T0 + 21, "mode": "off"}), T0 + 21) == [SetVisionReset(w.open_set.id)]


def test_recordings_that_were_not_saved_are_logged(caplog):
    w = _active()
    clip = f"{uuid.UUID(int=1)}/{uuid.UUID(int=99)}"
    with caplog.at_level(logging.INFO, logger="gymcore.workout"):
        error = {**recording(clip, "side", status="error"), "message": "OSError: No space left on device"}
        assert w.on_vision(ev(error), T0 + 100) == []
        assert w.on_vision(ev(recording(clip, "front", status="empty")), T0 + 100) == []
        assert w.on_vision(ev(recording(clip, "front", status="discarded")), T0 + 100) == []
    levels = [(r.levelno, r.getMessage()) for r in caplog.records]
    assert levels[0][0] == logging.WARNING and "No space left" in levels[0][1] and clip in levels[0][1]
    assert [lvl for lvl, _ in levels[1:]] == [logging.INFO, logging.INFO] and "empty" in levels[1][1]


def test_a_frame_edge_rejection_is_silent():
    """Someone at the edge of the side camera's image (walking past, loading plates) is not lifting: no notice."""
    w = _active("deadlift")
    reason = "torso at 3% of the image width: at the edge of the side camera's image, not lifting"
    assert w.on_vision(ev(rejected(T0 + 20, exercise="deadlift", reason=reason, code="frame_edge")), T0 + 20) == []
    assert w.view(T0 + 21)["notice"] is None


def test_a_too_close_rejection_is_silent():
    """Someone standing right at the side camera is not lifting: no notice."""
    w = _active("squat")
    reason = "torso 0.54 of the image height: someone right at the side camera, not lifting"
    assert w.on_vision(ev(rejected(T0 + 20, exercise="squat", reason=reason, code="too_close")), T0 + 20) == []
    assert w.view(T0 + 21)["notice"] is None
