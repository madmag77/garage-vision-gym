"""Form feedback in the workout (form-checks spec §6): each rep is judged by the exercise's form checks, with the
aims of the coaching the block was opened with."""

import logging
import uuid

from gymcore.coaching import Coaching
from gymcore.effects import RepAdded
from gymcore.workout import Block, Restored, SetRec, Workout

from fakes import CATALOGUE, T0, ev, ids, rep

ROW = Coaching(("Shoulders level: no twist at the top", "Eyes 1 m ahead, flat back"),
               {"lowering": 1.5, "twist": 6.0})  # fmt: skip


def _active(slug="dumbbell_row", coaching=ROW):
    w = Workout(CATALOGUE, new_id=ids())
    w.start(T0)
    w.select_exercise(slug, T0 + 1, None, coaching)
    return w


def _rep(w, t_end, *, count, lower=None, rise=None, slug="dumbbell_row", side="left", partial=False,
         partial_count=None, metrics=None):  # fmt: skip
    """One rep vision counted, with its measured lowering time (s) and twist (degrees)."""
    data = rep(t_end, exercise=slug, count=count, side=side, partial=partial, partial_count=partial_count,
               metrics={"lowering": lower, "twist": rise} if metrics is None else metrics)  # fmt: skip
    return [e for e in w.on_vision(ev(data), t_end + 0.05) if isinstance(e, RepAdded)]


def test_each_rep_is_judged_against_the_blocks_aims():
    w = _active()
    (first,) = _rep(w, T0 + 10, count=1, lower=0.8, rise=11.5)
    (second,) = _rep(w, T0 + 13, count=2, lower=1.5, rise=6.0)
    (third,) = _rep(w, T0 + 16, count=3, lower=1.6, rise=6.1)
    assert first.metrics == {"lowering": 0.8, "twist": 11.5, "form": ["lowering", "twist"]}
    assert second.metrics == {"lowering": 1.5, "twist": 6.0, "form": []}
    assert third.metrics == {"lowering": 1.6, "twist": 6.1, "form": ["twist"]}
    assert w.open_set.judged == [first.metrics, second.metrics, third.metrics]


def test_a_press_is_judged_by_its_own_checks_and_an_exercise_without_checks_keeps_no_values():
    press = _active("overhead_press", None)
    (added,) = _rep(press, T0 + 10, count=1, slug="overhead_press", side="right",
                    metrics={"lean_back": 14.0, "lockout": 170.0, "twist": 20.0})  # fmt: skip
    assert added.metrics == {"lean_back": 14.0, "lockout": 170.0, "form": ["lean_back"]}
    rdl = _active("romanian_deadlift", None)
    (added,) = _rep(rdl, T0 + 10, count=1, slug="romanian_deadlift", side="right", metrics={"lowering": 0.5})
    assert added.metrics == {"form": []}


def test_partial_reps_are_judged_but_not_kept_for_the_summary():
    w = _active()
    _rep(w, T0 + 10, count=1, lower=1.6, rise=2.0)
    (partial,) = _rep(w, T0 + 13, count=1, lower=0.7, rise=2.0, partial=True)
    assert partial.metrics["form"] == ["lowering"]
    assert len(w.open_set.judged) == 1  # full reps only


def test_the_worst_rep_is_numbered_among_the_full_reps_as_the_counter_showed_it():
    w = _active()
    _rep(w, T0 + 10, count=1, lower=1.6, rise=2.0)
    _rep(w, T0 + 13, count=1, lower=0.5, rise=2.0, partial=True)  # a partial: not a rep of the set
    _rep(w, T0 + 16, count=2, lower=1.0, rise=2.0)
    w.end_set(T0 + 20)
    lowering, rise = w.view(T0 + 21)["last_set"]["checks"]
    assert lowering["worst"] == {"rep": 2, "value": 1.0} and rise["worst"] is None


def test_without_a_coaching_record_the_yaml_aims_judge():
    w = _active(coaching=None)
    (added,) = _rep(w, T0 + 10, count=1, lower=0.8, rise=25.0)  # the YAML's aims: 1.5 s, 20 degrees
    assert added.metrics == {"lowering": 0.8, "twist": 25.0, "form": ["lowering", "twist"]}


def test_a_rep_from_an_older_vision_has_no_readings():
    w = _active()
    data = rep(T0 + 10, exercise="dumbbell_row", side="left", t_far=T0 + 9.2)  # no "metrics"
    (added,) = [e for e in w.on_vision(ev(data), T0 + 10.05) if isinstance(e, RepAdded)]
    assert added.metrics == {"lowering": None, "twist": None, "form": []}  # core no longer times the lowering


def test_the_coaching_is_the_one_the_exercise_was_chosen_with():
    w = _active()
    assert w.block.coaching == ROW
    w.select_exercise("dumbbell_row", T0 + 5, None, None)  # the same exercise again: nothing changes
    assert w.block.coaching == ROW
    w.select_exercise("squat", T0 + 6, None, None)
    assert w.block.coaching is None


def _set_of(w, start, lows, rise=11.5):
    """One set of left-arm reps 3 s apart, ended with the End set button."""
    for i, low in enumerate(lows):
        _rep(w, start + 3 * i, count=i + 1, lower=low, rise=rise)
    return w.end_set(start + 3 * len(lows))


def test_the_view_carries_the_exercises_coaching():
    w = _active()
    assert w.view(T0 + 2)["coaching"] == {"cues": list(ROW.cues), "targets": ROW.targets}
    assert _active(coaching=None).view(T0 + 2)["coaching"] is None


def test_the_last_set_is_summed_up_after_it_closes_and_hidden_during_the_next():
    w = _active()
    assert w.view(T0 + 2)["last_set"] is None
    _set_of(w, T0 + 10, [0.8, 0.9, 1.6])
    last = w.view(T0 + 25)["last_set"]
    assert last["position"] == 1 and last["reps"] == 3 and last["reps_by_side"] == {"left": 3, "right": 0}
    assert [(e["key"], e["value"], e["missed"], e["measured"]) for e in last["checks"]] == [
        ("lowering", 0.9, 2, 3), ("twist", 12.0, 3, 3)]  # fmt: skip
    assert last["headline"] == "Lowered too fast on 2 of 3 reps. Shoulders twisted on all 3."
    _rep(w, T0 + 60, count=1, lower=1.6, rise=2.0)
    assert w.view(T0 + 61)["last_set"] is None  # a set is open
    w.end_set(T0 + 62)
    assert w.view(T0 + 63)["last_set"]["position"] == 2  # replaced by the new set's


def test_a_discarded_set_brings_the_last_summary_back():
    w = _active()
    _set_of(w, T0 + 10, [0.8])
    _rep(w, T0 + 60, count=0, lower=1.6, partial=True, partial_count=1)  # only a partial rep: discarded on close
    w.end_set(T0 + 62)
    assert w.view(T0 + 63)["last_set"]["position"] == 1


def test_a_new_exercise_clears_the_summary_and_one_without_checks_has_none():
    w = _active()
    _set_of(w, T0 + 10, [0.8])
    w.select_exercise("romanian_deadlift", T0 + 30, None, ROW)
    assert w.view(T0 + 31)["last_set"] is None
    _rep(w, T0 + 40, count=1, slug="romanian_deadlift", side="right")
    w.end_set(T0 + 42)
    assert w.last_set is not None and w.view(T0 + 43)["last_set"] is None  # the RDL has no checks


def test_a_record_without_targets_keeps_the_yaml_aims():
    plain = _active(coaching=Coaching(("Flat back",), {}))
    _set_of(plain, T0 + 10, [0.8])
    last = plain.view(T0 + 20)["last_set"]
    assert [e["aim"] for e in last["checks"]] == [{"min": 1.5}, {"max": 20.0}]
    assert plain.view(T0 + 20)["coaching"]["cues"] == ["Flat back"]


def test_an_exercise_with_checks_gets_a_summary_without_a_coaching_record():
    """The YAML aims are the defaults: no stored record is needed."""
    w = Workout(CATALOGUE, new_id=ids())
    w.start(T0)
    w.select_exercise("overhead_press", T0 + 1, None, None)
    w.on_vision(ev(rep(T0 + 20, exercise="overhead_press", metrics={"lean_back": 14.0, "lockout": 130.0})), T0 + 20)
    w.on_vision(ev(rep(T0 + 23, count=2, exercise="overhead_press", metrics={"lean_back": 8.0, "lockout": 170.0})),
                T0 + 23)  # fmt: skip
    assert w.tick(T0 + 60)  # the backstop closes the set (8 s set gap + 12 s grace after T0 + 23)
    s = w.view(T0 + 61)["last_set"]
    assert [(e["key"], e["missed"]) for e in s["checks"]] == [("lean_back", 1), ("lockout", 1)]
    assert s["headline"] == "Leaned back on 1 rep. Elbows short of lockout on 1."  # one rep reads "1 rep", as before


def test_a_coaching_target_overrides_the_aim_for_the_next_selection():
    w = Workout(CATALOGUE, new_id=ids())
    w.start(T0)
    w.select_exercise("overhead_press", T0 + 1, None, Coaching((), {"lean_back": 15}))
    (added,) = [e for e in w.on_vision(ev(rep(T0 + 20, exercise="overhead_press", metrics={"lean_back": 14.0})),
                                       T0 + 20) if isinstance(e, RepAdded)]  # fmt: skip
    assert added.metrics == {"lean_back": 14.0, "lockout": None, "form": []}  # 14 is over the YAML's 12
    w.tick(T0 + 60)
    s = w.view(T0 + 61)["last_set"]
    assert s["checks"][0]["aim"] == {"max": 15.0} and s["checks"][0]["missed"] == 0
    assert s["checks"][1]["aim"] == {"min": 135.0}  # not overridden: the YAML aim


def test_a_record_with_a_target_that_is_not_a_check_is_logged_and_the_target_ignored(caplog):
    """An old record (min_lower_s, from before the checks) is read as it is stored: its stale key judges nothing."""
    with caplog.at_level(logging.WARNING, logger="gymcore.workout"):
        w = _active(coaching=Coaching((), {"min_lower_s": 2.0, "twist": 12}))
    assert "dumbbell_row" in caplog.text and "min_lower_s" in caplog.text and "twist" not in caplog.text
    (added,) = _rep(w, T0 + 10, count=1, lower=1.6, rise=11.5)
    assert added.metrics["form"] == []
    caplog.clear()
    with caplog.at_level(logging.WARNING, logger="gymcore.workout"):
        _active()
    assert caplog.text == ""


def test_restore_brings_back_the_coaching_and_the_last_set():
    sid, bid = uuid.UUID(int=1), uuid.UUID(int=2)
    judged = [{"lowering": 0.8, "twist": 11.5, "form": ["lowering", "twist"]}]
    done = SetRec(uuid.UUID(int=3), 1, 35.0, "auto", T0 + 10, reps=1, by_side={"left": 1, "right": 0},
                  last_t=T0 + 12, n_events=1, ended_t=T0 + 12, judged=judged)  # fmt: skip
    block = Block(bid, CATALOGUE["dumbbell_row"], 1, T0 + 5, ROW)
    w = Workout(CATALOGUE, new_id=ids())
    w.restore(Restored(sid, T0, 1, block, None, {"dumbbell_row": [done]}, None, T0 + 12, T0 + 12, done), T0 + 30)
    view = w.view(T0 + 30)
    assert view["coaching"]["targets"] == ROW.targets
    assert view["last_set"]["headline"] == "Lowered too fast on 1 rep. Shoulders twisted on 1 rep."


def test_a_restored_record_with_a_target_that_is_not_a_check_is_logged(caplog):
    block = Block(uuid.UUID(int=2), CATALOGUE["dumbbell_row"], 1, T0 + 5, Coaching((), {"min_lower_s": 1.5}))
    w = Workout(CATALOGUE, new_id=ids())
    with caplog.at_level(logging.WARNING, logger="gymcore.workout"):
        w.restore(Restored(uuid.UUID(int=1), T0, 1, block, None, {}, None, T0 + 5, None), T0 + 30)
    assert "dumbbell_row" in caplog.text and "min_lower_s" in caplog.text
    caplog.clear()
    with caplog.at_level(logging.WARNING, logger="gymcore.workout"):
        Workout(CATALOGUE, new_id=ids()).restore(Restored(uuid.UUID(int=1), T0, 1, None, None, {}, None, T0, None), T0)
        restored_row = Block(uuid.UUID(int=2), CATALOGUE["dumbbell_row"], 1, T0 + 5, ROW)
        Workout(CATALOGUE, new_id=ids()).restore(Restored(uuid.UUID(int=1), T0, 1, restored_row, None, {}, None,
                                                          T0 + 5, None), T0 + 30)  # fmt: skip
    assert caplog.text == ""


def test_a_restored_set_of_reps_stored_before_the_checks_has_no_reading():
    """Reps stored with the old keys are not rewritten (form-checks spec §8)."""
    sid, bid = uuid.UUID(int=1), uuid.UUID(int=2)
    judged = [{"lower_s": 0.8, "torso_rise_deg": 11.5, "form": ["rushed", "twist"]}]
    done = SetRec(uuid.UUID(int=3), 1, 35.0, "auto", T0 + 10, reps=1, by_side={"left": 1, "right": 0},
                  last_t=T0 + 12, n_events=1, ended_t=T0 + 12, judged=judged)  # fmt: skip
    block = Block(bid, CATALOGUE["dumbbell_row"], 1, T0 + 5, None)
    w = Workout(CATALOGUE, new_id=ids())
    w.restore(Restored(sid, T0, 1, block, None, {"dumbbell_row": [done]}, None, T0 + 12, T0 + 12, done), T0 + 30)
    last = w.view(T0 + 30)["last_set"]
    assert last["headline"] == "No lowering or twist reading for this set." and last["good"] is False


def test_ending_the_session_clears_the_summary():
    w = _active()
    _set_of(w, T0 + 10, [0.8])
    assert w.last_set is not None
    w.end(T0 + 30, "dashboard")
    assert w.last_set is None and w.view(T0 + 31)["last_set"] is None


def test_a_restored_open_set_hides_the_summary_and_discarding_it_brings_it_back():
    sid, bid = uuid.UUID(int=1), uuid.UUID(int=2)
    judged = [{"lowering": 0.8, "twist": 11.5, "form": ["lowering", "twist"]}]
    done = SetRec(uuid.UUID(int=3), 1, 35.0, "auto", T0 + 10, reps=1, by_side={"left": 1, "right": 0},
                  last_t=T0 + 12, n_events=1, ended_t=T0 + 12, judged=judged)  # fmt: skip
    partial = SetRec(uuid.UUID(int=4), 2, 35.0, "auto", T0 + 40, partial_reps=1, by_side={"left": 0, "right": 0},
                     last_t=T0 + 42, n_events=1, rest_before=T0 + 12)  # fmt: skip
    block = Block(bid, CATALOGUE["dumbbell_row"], 1, T0 + 5, ROW)
    w = Workout(CATALOGUE, new_id=ids())
    w.restore(Restored(sid, T0, 1, block, partial, {"dumbbell_row": [done]}, None, T0 + 42, None, done), T0 + 50)
    assert w.view(T0 + 50)["last_set"] is None  # a set is open
    w.end_set(T0 + 51)  # only a partial rep: discarded
    assert w.view(T0 + 52)["last_set"]["position"] == 1
