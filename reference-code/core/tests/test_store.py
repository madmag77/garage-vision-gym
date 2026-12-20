import uuid

import pytest
from sqlalchemy import func, select

from gymcore.coaching import Coaching, CoachingIn
from gymcore.coaching_store import put_coaching
from gymcore.db import Database
from gymcore.effects import (
    BlockClosed,
    BlockOpened,
    JobQueued,
    RecordingSaved,
    RepAdded,
    SessionClosed,
    SessionOpened,
    SetClosed,
    SetDiscarded,
    SetOpened,
    SetWeight,
)
from gymcore.models import ExerciseRow, JobRow, RecordingRow, RepRow, SessionRow, SetRow
from gymcore.store import apply, load_last_session, load_open, load_recent_sessions, sync_exercises
from gymcore.timeutil import to_t

from fakes import CATALOGUE, T0

pytestmark = pytest.mark.db
U = uuid.UUID


def _rep(rep_id, set_id, pos, t_end, reps, partial=False, side=None, by_side=None, vision=None):
    """vision: (vision's set number, count, partial_count) at this rep."""
    vision_set, counts = (vision[0], vision[1:]) if vision else (None, None)
    return RepAdded(U(int=rep_id), set_id, pos, t_end - 2, t_end - 1, t_end, partial, side, "3d", reps, int(partial),
                    by_side, vision_set, counts)  # fmt: skip


async def _setup(db):
    await sync_exercises(db, CATALOGUE)


async def _session(db, sid, t0, sets):
    """A closed squat session; sets: weights."""
    bid = U(int=sid.int + 1000)
    fx = [SessionOpened(sid, t0), BlockOpened(bid, sid, "squat", 1, t0 + 1)]
    for i, kg in enumerate(sets):
        set_id = U(int=sid.int + 2000 + i)
        fx += [SetOpened(set_id, bid, i + 1, kg, "auto", t0 + 10 + 60 * i),
               _rep(sid.int + 3000 + i, set_id, 1, t0 + 12 + 60 * i, 1),
               SetClosed(set_id, t0 + 12 + 60 * i, 1, 0, None)]  # fmt: skip
    fx += [BlockClosed(bid, t0 + 500), SessionClosed(sid, t0 + 500, "dashboard", t0 + 500)]
    await apply(db, fx)


async def test_sync_exercises_upserts_the_catalogue(db_url):
    db = Database(db_url)
    try:
        await sync_exercises(db, CATALOGUE)
        await sync_exercises(db, CATALOGUE)
        async with db.sessions() as s:
            rows = {r.slug: r for r in (await s.scalars(select(ExerciseRow))).all()}
        assert set(rows) == set(CATALOGUE) and rows["curl"].sides == "each"
        assert rows["squat"].counter_config["signal"] == "knee_angle"
    finally:
        await db.dispose()


async def test_a_whole_set_is_saved(db_url):
    db = Database(db_url)
    try:
        await _setup(db)
        sid, bid, set_id = U(int=1), U(int=2), U(int=3)
        await apply(db, [SessionOpened(sid, T0), BlockOpened(bid, sid, "dumbbell_row", 1, T0 + 1),
                         SetOpened(set_id, bid, 1, 30.0, "auto", T0 + 10)])  # fmt: skip
        await apply(db, [_rep(10, set_id, 1, T0 + 12, 1, side="left", by_side={"left": 1, "right": 0})], fast=True)
        await apply(db, [_rep(11, set_id, 2, T0 + 15, 1, partial=True, side="left", by_side={"left": 1, "right": 0}),
                         SetWeight(set_id, 32.5, "voice"),
                         SetClosed(set_id, T0 + 15, 1, 1, {"left": 1, "right": 0}),
                         RecordingSaved(set_id, "side", f"{sid}/{set_id}/side.h264", T0 + 5, T0 + 17),
                         RecordingSaved(U(int=999), "side", "gone/side.h264", T0, T0 + 1),  # discarded set: ignored
                         BlockClosed(bid, T0 + 100), SessionClosed(sid, T0 + 100, "dashboard", T0 + 100),
                         JobQueued("analysis", sid)])  # fmt: skip
        async with db.sessions() as s:
            row = await s.get(SetRow, set_id)
            assert (row.reps, row.partial_reps, row.weight_kg, row.weight_source) == (1, 1, 32.5, "voice")
            assert row.reps_by_side == {"left": 1, "right": 0} and to_t(row.ended_at) == T0 + 15
            reps = (await s.scalars(select(RepRow).order_by(RepRow.position))).all()
            assert [r.flags for r in reps] == [{"source": "3d"}, {"source": "3d", "partial": True}]
            assert reps[0].side == "left"
            assert (await s.scalar(select(func.count()).select_from(RecordingRow))) == 1
            assert (await s.get(SessionRow, sid)).ended_reason == "dashboard"
            job = (await s.scalars(select(JobRow))).one()
            assert (job.kind, job.status, job.session_id) == ("analysis", "queued", sid)
    finally:
        await db.dispose()


async def test_a_discarded_set_leaves_nothing(db_url):
    db = Database(db_url)
    try:
        await _setup(db)
        sid, bid, set_id = U(int=1), U(int=2), U(int=3)
        await apply(db, [SessionOpened(sid, T0), BlockOpened(bid, sid, "squat", 1, T0 + 1),
                         SetOpened(set_id, bid, 1, None, "auto", T0 + 10), _rep(4, set_id, 1, T0 + 12, 0, partial=True),
                         SetDiscarded(set_id), SetOpened(U(int=5), bid, 1, None, "auto", T0 + 60)])  # fmt: skip
        async with db.sessions() as s:
            assert (await s.scalar(select(func.count()).select_from(RepRow))) == 0
            assert (await s.scalars(select(SetRow.id))).all() == [U(int=5)]
    finally:
        await db.dispose()


async def test_an_open_workout_is_read_back(db_url):
    db = Database(db_url)
    try:
        await _setup(db)
        await _session(db, U(int=100), T0 - 86400, [60.0, 80.0])
        sid, b1, b2 = U(int=1), U(int=2), U(int=3)
        await apply(db, [
            SessionOpened(sid, T0), BlockOpened(b1, sid, "squat", 1, T0 + 1),
            SetOpened(U(int=10), b1, 1, 60.0, "auto", T0 + 10), _rep(11, U(int=10), 1, T0 + 12, 1),
            SetClosed(U(int=10), T0 + 12, 1, 0, None), BlockClosed(b1, T0 + 30),
            BlockOpened(b2, sid, "dumbbell_row", 2, T0 + 30),
            SetOpened(U(int=20), b2, 1, 30.0, "auto", T0 + 40),
            _rep(21, U(int=20), 1, T0 + 42, 1, side="left", by_side={"left": 1, "right": 0}, vision=(3, 1, 0)),
            _rep(22, U(int=20), 2, T0 + 44, 1, partial=True, side="left", by_side={"left": 1, "right": 0},
                 vision=(3, 1, 1)),
        ])  # fmt: skip
        r = await load_open(db, CATALOGUE)
        assert r.session_id == sid and r.started_t == T0 and r.n_blocks == 2
        assert r.block.id == b2 and r.block.exercise.slug == "dumbbell_row"
        assert r.open_set.id == U(int=20) and r.open_set.reps == 1 and r.open_set.by_side == {"left": 1, "right": 0}
        assert r.open_set.n_events == 2 and r.open_set.last_t == T0 + 44
        assert r.open_set.vision_set == 3 and r.open_set.vision_counts == (1, 1)  # vision's numbering, kept
        assert r.open_set.clip == f"{sid}/{U(int=20)}"
        today = {slug: [(x.position, x.weight_kg) for x in done] for slug, done in r.today.items()}
        assert today == {"squat": [(1, 60.0)]}
        assert r.last_activity == T0 + 44 and r.rest_since is None
        assert r.open_set.rest_before == T0 + 12  # the rest timer comes back if the open set is discarded
        assert r.last_session is None  # no earlier dumbbell rows
    finally:
        await db.dispose()


async def test_nothing_open_reads_back_as_none(db_url):
    db = Database(db_url)
    try:
        await _setup(db)
        await _session(db, U(int=100), T0, [60.0])
        assert await load_open(db, CATALOGUE) is None
    finally:
        await db.dispose()


async def test_last_session_is_the_most_recent_other_session_with_that_exercise(db_url):
    db = Database(db_url)
    try:
        await _setup(db)
        await _session(db, U(int=100), T0 - 2 * 86400, [50.0])
        await _session(db, U(int=200), T0 - 86400, [60.0, 80.0, 100.0])
        last = await load_last_session(db, "squat", exclude=None)
        assert last.started_t == T0 - 86400 and [p.weight_kg for p in last.sets] == [60.0, 80.0, 100.0]
        assert [p.position for p in last.sets] == [1, 2, 3] and last.sets[0].reps == 1
        last = await load_last_session(db, "squat", exclude=U(int=200))
        assert [p.weight_kg for p in last.sets] == [50.0]
        assert await load_last_session(db, "curl", exclude=None) is None
    finally:
        await db.dispose()


async def test_recent_sessions_are_the_last_three_with_that_exercise_newest_first(db_url):
    db = Database(db_url)
    try:
        await _setup(db)
        for i, kg in enumerate([40.0, 50.0, 60.0, 70.0]):
            await _session(db, U(int=100 + i), T0 - (4 - i) * 86400, [kg])
        recent = await load_recent_sessions(db, "squat", exclude=U(int=103))
        assert [r.sets[0].weight_kg for r in recent] == [60.0, 50.0, 40.0]
        assert [r.started_t for r in recent] == [T0 - 2 * 86400, T0 - 3 * 86400, T0 - 4 * 86400]
        assert len(await load_recent_sessions(db, "squat", exclude=None)) == 3
        assert await load_recent_sessions(db, "curl", exclude=None) == ()
    finally:
        await db.dispose()


async def test_a_reps_metrics_are_saved(db_url):
    db = Database(db_url)
    try:
        await _setup(db)
        sid, bid, set_id = U(int=1), U(int=2), U(int=10)
        judged = {"lowering": 0.8, "twist": 11.5, "form": ["lowering", "twist"]}
        await apply(db, [
            SessionOpened(sid, T0), BlockOpened(bid, sid, "dumbbell_row", 1, T0 + 1),
            SetOpened(set_id, bid, 1, 35.0, "auto", T0 + 10),
            RepAdded(U(int=11), set_id, 1, T0 + 10, T0 + 11.2, T0 + 12, False, "left", "3d", 1, 0,
                     {"left": 1, "right": 0}, metrics=judged),
            _rep(12, set_id, 2, T0 + 15, 2),  # no metrics: {}
        ])  # fmt: skip
        async with db.sessions() as s:
            stored = (await s.execute(select(RepRow.metrics).order_by(RepRow.position))).scalars().all()
        assert stored == [judged, {}]
    finally:
        await db.dispose()


async def test_restore_reads_the_last_closed_sets_judged_reps_and_the_coaching(db_url):
    db = Database(db_url)
    try:
        await _setup(db)
        await put_coaching(
            db, "dumbbell_row", CoachingIn.model_validate({"cues": ["Flat back"], "targets": {"lowering": 2}})
        )
        sid, bid = U(int=1), U(int=2)
        judged = {"lowering": 0.8, "twist": 11.5, "form": ["lowering", "twist"]}
        reps = []
        for set_no, set_id in ((1, U(int=10)), (2, U(int=20))):
            t = T0 + 100 * set_no
            reps += [
                SetOpened(set_id, bid, set_no, 35.0, "auto", t),
                RepAdded(U(int=set_no * 10 + 1), set_id, 1, t, t + 1.2, t + 2, False, "left", "3d", 1, 0,
                         {"left": 1, "right": 0}, metrics=judged),
                RepAdded(U(int=set_no * 10 + 2), set_id, 2, t + 3, t + 4.2, t + 5, True, "left", "3d", 1, 1,
                         {"left": 1, "right": 0}, metrics={"lowering": 0.8, "twist": 2.0, "form": ["lowering"]}),
                SetClosed(set_id, t + 5, 1, 1, {"left": 1, "right": 0}),
            ]  # fmt: skip
        await apply(db, [SessionOpened(sid, T0), BlockOpened(bid, sid, "dumbbell_row", 1, T0 + 1), *reps])
        r = await load_open(db, CATALOGUE)
        assert r.block.coaching == Coaching(("Flat back",), {"lowering": 2.0})
        assert r.last_closed.id == U(int=20) and r.last_closed.judged == [judged]  # full reps only
    finally:
        await db.dispose()


async def test_restore_has_no_last_set_when_the_current_block_has_none(db_url):
    db = Database(db_url)
    try:
        await _setup(db)
        sid, b1, b2 = U(int=1), U(int=2), U(int=3)
        await apply(db, [
            SessionOpened(sid, T0), BlockOpened(b1, sid, "squat", 1, T0 + 1),
            SetOpened(U(int=10), b1, 1, 60.0, "auto", T0 + 10), _rep(11, U(int=10), 1, T0 + 12, 1),
            SetClosed(U(int=10), T0 + 12, 1, 0, None), BlockClosed(b1, T0 + 30),
            BlockOpened(b2, sid, "squat", 2, T0 + 30),  # the same exercise again, in a new block
        ])  # fmt: skip
        r = await load_open(db, CATALOGUE)
        assert [x.id for x in r.today["squat"]] == [U(int=10)]  # today's set is there, in the earlier block
        assert r.last_closed is None and r.block.coaching is None
    finally:
        await db.dispose()


async def test_a_manual_set_keeps_its_number_and_is_read_back(db_url):
    """A manual exercise's set has no rep rows: its stored number is the set's (not recounted from rows), and its
    metres come back in load_open and load_last_session."""
    db = Database(db_url)
    try:
        await _setup(db)
        old, sid = U(int=1), U(int=100)
        ob, os_ = U(int=2), U(int=3)
        await apply(db, [
            SessionOpened(old, T0 - 86400), BlockOpened(ob, old, "farmers_walk", 1, T0 - 86399),
            SetOpened(os_, ob, 1, 60.0, "watch", T0 - 86390), SetClosed(os_, T0 - 86360, 0, 0, None, distance_m=40.0),
            BlockClosed(ob, T0 - 86000), SessionClosed(old, T0 - 86000, "watch", T0 - 86000),
        ])  # fmt: skip
        bid, s1, s2 = U(int=101), U(int=102), U(int=103)
        await apply(db, [
            SessionOpened(sid, T0), BlockOpened(bid, sid, "pullup", 1, T0 + 1),
            SetOpened(s1, bid, 1, None, "auto", T0 + 10), SetClosed(s1, T0 + 40, 8, 0, None),
            SetOpened(s2, bid, 2, None, "auto", T0 + 100),
        ])  # fmt: skip
        r = await load_open(db, CATALOGUE)
        (closed,) = r.today["pullup"]
        assert closed.reps == 8 and closed.ended_t == T0 + 40  # not recounted from (no) rep rows
        assert r.open_set.id == s2 and r.open_set.started_t == T0 + 100
        last = await load_last_session(db, "farmers_walk", exclude=sid)
        assert last.sets[0].distance_m == 40.0 and last.sets[0].weight_kg == 60.0
        async with db.sessions() as s:
            walk = await s.get(ExerciseRow, "farmers_walk")
        assert walk.measure == "distance" and walk.views is None
    finally:
        await db.dispose()


async def test_a_sets_heart_rate_is_stored_and_read_back(db_url):
    db = Database(db_url)
    try:
        await _setup(db)
        sid, bid, s1, s2 = U(int=100), U(int=101), U(int=102), U(int=103)
        await apply(db, [
            SessionOpened(sid, T0), BlockOpened(bid, sid, "squat", 1, T0 + 1),
            SetOpened(s1, bid, 1, 100.0, "auto", T0 + 10), _rep(1, s1, 1, T0 + 12, 1),
            SetClosed(s1, T0 + 12, 1, 0, None, hr_start=96, hr_avg=128, hr_max=151),
            SetOpened(s2, bid, 2, 100.0, "auto", T0 + 70), _rep(2, s2, 1, T0 + 72, 1),
            SetClosed(s2, T0 + 72, 1, 0, None),
        ])  # fmt: skip
        r = await load_open(db, CATALOGUE)
        first, second = r.today["squat"]
        assert (first.hr_start, first.hr_avg, first.hr_max) == (96, 128, 151)
        assert (second.hr_start, second.hr_avg, second.hr_max) == (None, None, None)
        async with db.sessions() as s:
            row = await s.get(SetRow, s1)
        assert (row.hr_start, row.hr_avg, row.hr_max) == (96, 128, 151)
    finally:
        await db.dispose()
