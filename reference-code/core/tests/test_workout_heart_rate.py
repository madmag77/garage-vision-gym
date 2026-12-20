"""Heart rate in the workout state machine (heart-rate spec §2): the live reading, each set's three numbers, and the
15 minutes of readings core keeps in memory."""

import uuid

import pytest

from gymcore.effects import SetClosed
from gymcore.timeutil import iso
from gymcore.workout import HR_KEEP_S, Block, NoSession, Restored, SetRec, Workout

from fakes import CATALOGUE, T0, ev, ids, rep


def _active(slug="squat"):
    w = Workout(CATALOGUE, new_id=ids())
    w.start(T0)
    w.select_exercise(slug, T0 + 1)
    return w


def _beats(w, readings):
    """readings: (t, bpm), each arriving at its own time."""
    for t, bpm in readings:
        assert w.heart_rate(bpm, t, t) == []  # never an effect: nothing is stored as it arrives


def _numbers(effects):
    (closed,) = [e for e in effects if isinstance(e, SetClosed)]
    return closed.hr_start, closed.hr_avg, closed.hr_max


def test_the_newest_reading_is_the_live_heart_rate():
    w = _active()
    assert w.view(T0 + 2)["heart_rate"] is None  # until the session's first reading
    w.heart_rate(120, T0 + 10, T0 + 10.4)
    w.heart_rate(118, T0 + 5, T0 + 10.6)  # taken earlier, arrived later: kept for the sets, not shown
    assert w.view(T0 + 11)["heart_rate"] == {"bpm": 120, "at": iso(T0 + 10)}
    w.end(T0 + 20, "watch")
    assert w.view(T0 + 21)["heart_rate"] is None and w.heart_rates == ()


def test_a_reading_needs_a_workout():
    with pytest.raises(NoSession):
        Workout(CATALOGUE).heart_rate(120, T0, T0)


def test_a_sets_numbers_come_from_the_readings_around_it():
    w = _active()
    _beats(w, [(T0 + 5, 90), (T0 + 15, 96)])
    w.on_vision(ev(rep(T0 + 20)), T0 + 20)  # the set starts at the first rep's start, T0 + 18
    _beats(w, [(T0 + 20, 120)])
    w.on_vision(ev(rep(T0 + 23, count=2)), T0 + 23)
    _beats(w, [(T0 + 25, 140)])
    w.on_vision(ev(rep(T0 + 26, count=3)), T0 + 26)
    assert _numbers(w.end_set(T0 + 27)) == (96, 130, 140)  # ends at the last rep's end, T0 + 26
    s = w.view(T0 + 28)["sets"][0]
    assert (s["hr_start"], s["hr_avg"], s["hr_max"]) == (96, 130, 140)


def test_without_a_recent_reading_before_the_set_hr_start_is_its_first_and_the_mean_rounds_half_up():
    w = _active()
    _beats(w, [(T0 + 2, 80)])  # 46 s before the set: too old to say how recovered the lifter was
    w.on_vision(ev(rep(T0 + 50)), T0 + 50)  # starts at T0 + 48
    _beats(w, [(T0 + 49, 101), (T0 + 50, 102)])
    assert _numbers(w.end_set(T0 + 51)) == (101, 102, 102)


def test_a_set_with_no_reading_inside_it_gets_none():
    w = _active()
    _beats(w, [(T0 + 15, 96)])  # recent, but before the set
    w.on_vision(ev(rep(T0 + 20)), T0 + 20)
    assert _numbers(w.end_set(T0 + 21)) == (None, None, None)
    assert w.view(T0 + 22)["sets"][0]["hr_avg"] is None
    w2 = _active()
    w2.on_vision(ev(rep(T0 + 20)), T0 + 20)
    assert _numbers(w2.end_set(T0 + 21)) == (None, None, None)  # no Watch at all


def test_a_reading_that_arrives_after_the_set_closed_does_not_change_it():
    w = _active()
    w.on_vision(ev(rep(T0 + 20)), T0 + 20)  # T0 + 18 to T0 + 20
    _beats(w, [(T0 + 19, 110)])
    assert _numbers(w.end_set(T0 + 21)) == (110, 110, 110)
    assert w.heart_rate(150, T0 + 20, T0 + 22) == []  # taken during the set, arrived after it closed
    assert w.view(T0 + 23)["sets"][0]["hr_avg"] == 110


def _restored_mid_set():
    """Core restarted at T0 + 110 with squat set 1 open since T0 + 100 (2 reps)."""
    sid, bid, set_id = uuid.UUID(int=1), uuid.UUID(int=2), uuid.UUID(int=4)
    open_set = SetRec(set_id, 1, 100.0, "auto", T0 + 100, reps=2, last_t=T0 + 106, n_events=2, clip=f"{sid}/{set_id}")
    return Restored(sid, T0, 1, Block(bid, CATALOGUE["squat"], 1, T0 + 5), open_set, {}, None, T0 + 106, None)


def test_a_set_open_across_a_core_restart_gets_none_and_the_next_set_gets_them():
    """The readings before the restart went with core's memory: the set's numbers would describe its end only."""
    w = Workout(CATALOGUE, new_id=ids())
    w.restore(_restored_mid_set(), T0 + 110)
    _beats(w, [(T0 + 112, 130), (T0 + 116, 140)])
    w.on_vision(ev(rep(T0 + 118, set=3, count=3)), T0 + 118)  # the same set: it adopts vision's set number
    assert _numbers(w.end_set(T0 + 120)) == (None, None, None)
    w.on_vision(ev(rep(T0 + 130, set=4, count=1)), T0 + 130)  # T0 + 128 to T0 + 130: after the restart
    _beats(w, [(T0 + 129, 150)])
    assert _numbers(w.end_set(T0 + 131)) == (140, 150, 150)


def test_a_manual_set_gets_them_too():
    w = _active("side_plank")
    _beats(w, [(T0 + 8, 100)])
    w.start_set(T0 + 10)
    _beats(w, [(T0 + 20, 130), (T0 + 30, 150)])
    fx = w.end_set(T0 + 40)
    assert _numbers(fx) == (100, 140, 150)
    (closed,) = [e for e in fx if isinstance(e, SetClosed)]
    assert closed.duration_s == 30.0


def test_readings_older_than_15_minutes_are_dropped():
    w = _active()
    _beats(w, [(T0 + 5 * i, 100 + i % 50) for i in range(1, 400)])  # 33 minutes, one every 5 s
    newest = T0 + 5 * 399
    assert len(w.heart_rates) == 181 and w.heart_rates[0].t == newest - HR_KEEP_S
    assert [r.t for r in w.heart_rates] == sorted(r.t for r in w.heart_rates)


def test_readings_do_not_keep_a_workout_open():
    w = _active()
    _beats(w, [(T0 + 5 * i, 100) for i in range(1, 250)])  # 20 min 45 s of a Watch on the wrist, nothing else
    assert w.last_activity == T0 + 1
    assert w.tick(T0 + 1202)[-1].kind == "analysis"  # the 20-minute timeout ends it, as without a Watch


def test_a_steps_copy_shares_the_readings_and_leaves_the_original_alone():
    w = _active()
    _beats(w, [(T0 + 5, 90)])
    c = w.copy()
    assert c.heart_rates[0] is w.heart_rates[0]
    c.heart_rate(120, T0 + 10, T0 + 10)
    assert len(w.heart_rates) == 1 and w.hr_latest.bpm == 90
