import uuid

from gymcore.effects import RepAdded, SetClosed, VisionCommand
from gymcore.workout import RESTORE_GRACE_S, Block, Restored, SetRec, Workout

from fakes import CATALOGUE, T0, ev, ids, rep, set_idle


def _restored():
    sid, bid = uuid.UUID(int=1), uuid.UUID(int=2)
    done = SetRec(uuid.UUID(int=3), 1, 100.0, "auto", T0 + 10, reps=5, last_t=T0 + 25, n_events=5, ended_t=T0 + 25)
    block = Block(bid, CATALOGUE["squat"], 1, T0 + 5)
    open_set = SetRec(uuid.UUID(int=4), 2, 100.0, "auto", T0 + 100, reps=2, last_t=T0 + 106, n_events=2,
                      clip=f"{sid}/{uuid.UUID(int=4)}")  # fmt: skip
    return Restored(sid, T0, 1, block, open_set, {"squat": [done]}, None, T0 + 106, None)


def test_restore_gives_the_same_view_as_before_the_restart():
    w = Workout(CATALOGUE, new_id=ids())
    w.restore(_restored(), T0 + 110)
    view = w.view(T0 + 110)
    assert view["state"] == "set" and view["exercise"]["slug"] == "squat"
    assert [(s["position"], s["reps"], s["open"]) for s in view["sets"]] == [(1, 5, False), (2, 2, True)]


def test_after_a_restore_the_next_rep_adopts_visions_set_number():
    w = Workout(CATALOGUE, new_id=ids())
    w.restore(_restored(), T0 + 110)
    fx = w.on_vision(ev(rep(T0 + 109, set=3, count=3)), T0 + 109)
    (added,) = [e for e in fx if isinstance(e, RepAdded)]
    assert added.position == 3 and added.set_reps == 3  # same set, not a new one
    fx = w.on_vision(ev(set_idle(T0 + 118, set=3)), T0 + 118)
    assert isinstance(fx[0], SetClosed) and fx[0].reps == 3


def test_restore_keeps_the_idle_timeout_running_from_the_last_activity():
    w = Workout(CATALOGUE, new_id=ids())
    w.restore(_restored(), T0 + 110)
    assert w.tick(T0 + 106 + 1201)[-1].kind == "analysis"


def _open_set(reps: int, *, last_t: float = T0 + 106) -> Restored:
    """A squat block whose first set is open with `reps` reps; vision counts it as its set 1."""
    sid, bid, oid = uuid.UUID(int=1001), uuid.UUID(int=1002), uuid.UUID(int=1004)
    open_set = SetRec(oid, 1, 100.0, "auto", T0 + 100, reps=reps, last_t=last_t, n_events=reps, vision_set=1,
                      vision_counts=(reps, 0), clip=f"{sid}/{oid}")  # fmt: skip
    return Restored(sid, T0, 1, Block(bid, CATALOGUE["squat"], 1, T0 + 5), open_set, {}, None, last_t, None)


def _sets(w, now):
    return [(s["position"], s["reps"], s["open"]) for s in w.view(now)["sets"]]


def test_a_rep_vision_sends_again_after_a_restore_is_not_counted_twice():
    w = Workout(CATALOGUE, new_id=ids())
    w.restore(_open_set(2), T0 + 110)  # rep 2 was saved, core's answer never reached vision
    assert w.on_vision(ev(rep(T0 + 106, set=1, count=2)), T0 + 112) == []  # vision sends it again
    fx = w.on_vision(ev(rep(T0 + 114, set=1, count=3)), T0 + 114)
    assert [e.set_reps for e in fx if isinstance(e, RepAdded)] == [3]


def test_visions_end_of_a_restored_set_ends_it_and_its_next_set_is_a_new_one():
    w = Workout(CATALOGUE, new_id=ids())
    w.restore(_open_set(5), T0 + 115)
    fx = w.on_vision(ev(set_idle(T0 + 114, set=1, count=5)), T0 + 115)  # vision ended it while core restarted
    assert isinstance(fx[0], SetClosed) and fx[0].reps == 5
    w.on_vision(ev(rep(T0 + 120, set=2, count=1)), T0 + 120)
    assert _sets(w, T0 + 121) == [(1, 5, False), (2, 1, True)]


def test_the_backstop_waits_for_visions_queued_events_after_a_restore():
    w = Workout(CATALOGUE, new_id=ids())
    w.restore(_open_set(5), T0 + 166)  # core was down a minute: vision ended set 1 and is in set 2
    assert w.tick(T0 + 166) == [] and w.tick(T0 + 166 + RESTORE_GRACE_S - 0.1) == []
    fx = w.on_vision(ev(set_idle(T0 + 114, set=1, count=5)), T0 + 166.1)
    for i in range(1, 4):
        fx += w.on_vision(ev(rep(T0 + 150 + 2 * i, set=2, count=i)), T0 + 166.2)
    assert _sets(w, T0 + 167) == [(1, 5, False), (2, 3, True)]
    assert not [e for e in fx if isinstance(e, VisionCommand) and e.command["command"] == "reset_set"]


def test_after_the_grace_period_the_backstop_ends_a_restored_set():
    w = Workout(CATALOGUE, new_id=ids())
    w.restore(_open_set(5), T0 + 166)
    fx = w.tick(T0 + 166 + RESTORE_GRACE_S + 0.1)
    assert isinstance(fx[0], SetClosed) and fx[-1] == VisionCommand({"command": "reset_set"})


def test_a_restored_rest_sends_the_last_sets_record_stop_again():
    """It may have been lost in the restart (queued, not yet sent); vision ignores a stop for a clip it has ended."""
    sid, bid = uuid.UUID(int=1001), uuid.UUID(int=1002)
    one = SetRec(uuid.UUID(int=3), 1, 100.0, "auto", T0 + 10, reps=5, last_t=T0 + 25, n_events=5, ended_t=T0 + 25,
                 clip=f"{sid}/{uuid.UUID(int=3)}")  # fmt: skip
    two = SetRec(uuid.UUID(int=4), 2, 100.0, "auto", T0 + 90, reps=5, last_t=T0 + 105, n_events=5, ended_t=T0 + 105,
                 clip=f"{sid}/{uuid.UUID(int=4)}")  # fmt: skip
    r = Restored(sid, T0, 1, Block(bid, CATALOGUE["squat"], 1, T0 + 5), None, {"squat": [one, two]}, None,
                 T0 + 105, T0 + 105)  # fmt: skip
    fx = Workout(CATALOGUE, new_id=ids()).restore(r, T0 + 130)
    assert fx == [VisionCommand({"command": "record_stop", "clip": two.clip, "t_to": T0 + 107.0, "discard": False})]


def test_a_restored_open_set_sends_its_record_start_again():
    """It may have been lost in the restart; vision keeps a clip it is already recording when its start comes again
    (and starts it, from the same t_from, when the first start never arrived)."""
    r = _open_set(2)
    fx = Workout(CATALOGUE, new_id=ids()).restore(r, T0 + 110)
    assert fx == [VisionCommand({"command": "record_start", "clip": r.open_set.clip, "t_from": T0 + 95.0})]


def test_a_restored_empty_session_sends_nothing():
    empty = Restored(uuid.UUID(int=1001), T0, 0, None, None, {}, None, T0, None)
    assert Workout(CATALOGUE, new_id=ids()).restore(empty, T0 + 10) == []


def test_a_weight_given_before_the_restart_stays_after_it():
    sid, bid = uuid.UUID(int=1), uuid.UUID(int=2)
    done = SetRec(uuid.UUID(int=3), 1, 70.0, "voice", T0 + 10, reps=5, last_t=T0 + 25, n_events=5, ended_t=T0 + 25)
    restored = Restored(sid, T0, 1, Block(bid, CATALOGUE["squat"], 1, T0 + 5), None, {"squat": [done]}, None,
                        T0 + 25, None)  # fmt: skip
    w = Workout(CATALOGUE, new_id=ids())
    w.restore(restored, T0 + 40)
    assert w.view(T0 + 40)["next"] == {"position": 2, "weight_kg": 70.0, "weight_source": "auto"}
