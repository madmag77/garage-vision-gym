"""Postgres going away under core (review of M3 batches 3-5, item 1): the in-memory workout never runs ahead of what
is stored, a rep vision resends after the outage is counted once, and core restarts cleanly after one."""

import asyncio
import contextlib
import json
import logging
import uuid

import pytest
from sqlalchemy import exc as sa_exc
from sqlalchemy import func, select, text

from gymcore import store
from gymcore.db import Database
from gymcore.hub import Hub
from gymcore.models import RepRow, SessionRow, SetRow
from gymcore.service import (
    RECOVER_EVERY_S,
    Core,
    DatabaseFailed,
    NotApplied,
    Unavailable,
    database_offline,
    run_ticker,
)
from gymcore.timeutil import iso
from gymcore.vision_events import parse_event
from gymcore.vision_link import VisionLink

from fakes import CATALOGUE, T0, TOKEN, Clock, FakeVision, rep

pytestmark = pytest.mark.db


class FlakyDatabase(Database):
    """The test database, with an outage switch: while `down`, every new database session fails to connect, as when
    Postgres is stopped."""

    def __init__(self, url: str) -> None:
        super().__init__(url)
        real = self.sessions
        self.down = False

        def sessions():
            if self.down:
                raise ConnectionRefusedError("Postgres is down (test)")
            return real()

        self.sessions = sessions


async def _core(db_url, clock):
    core = Core(FlakyDatabase(db_url), VisionLink(FakeVision()), Hub(), CATALOGUE, clock=clock, version="test")
    await core.start()
    return core


async def _rep(core, clock, n, *, set=1):
    clock.t = max(clock.t, T0 + 10 + 3 * n + 0.05)  # later if the outage held it up
    await core.vision_event(parse_event(rep(T0 + 10 + 3 * n, set=set, count=n)))


def _postgres_back(core, clock):
    """Postgres answers again, and it is time for core to try it (RECOVER_EVERY_S after its last failed try)."""
    core.db.down = False
    clock.t = core.reload_tried + RECOVER_EVERY_S


def _sets(core):
    return [(s["position"], s["reps"], s["open"]) for s in core.view()["sets"]]


async def _stored(db):
    """(sets.reps, rep rows, max rep position) for each set."""
    async with db.sessions() as s:
        rows = await s.execute(
            select(SetRow.reps, func.count(RepRow.id), func.max(RepRow.position))
            .outerjoin(RepRow, RepRow.set_id == SetRow.id).group_by(SetRow.id).order_by(SetRow.position)
        )  # fmt: skip
        return [tuple(r) for r in rows.all()]


async def _squat(db_url, clock):
    core = await _core(db_url, clock)
    await core.start_session()
    await core.select_exercise("squat")
    return core


async def test_a_save_failing_while_postgres_is_down_leaves_the_workout_as_stored(db_url):
    clock = Clock()
    core = await _squat(db_url, clock)
    try:
        await _rep(core, clock, 1)
        await _rep(core, clock, 2)
        core.db.down = True
        with pytest.raises(Unavailable):
            await _rep(core, clock, 3)  # the save fails, and so does the reload
        assert core.dirty and _sets(core) == [(1, 2, True)]
        assert core.view()["db_ok"] is False and core.view()["db_problem"] == "offline"
        with pytest.raises(Unavailable):  # nothing is applied until Postgres answers again
            await _rep(core, clock, 4)
        with pytest.raises(Unavailable):
            await core.set_weight(80, "dashboard")
        assert _sets(core) == [(1, 2, True)] and core.view()["sets"][0]["weight_kg"] != 80
    finally:
        core.db.down = False
        await core.db.dispose()


async def test_the_rep_resent_after_the_outage_is_counted_once(db_url):
    clock = Clock()
    core = await _squat(db_url, clock)
    try:
        await _rep(core, clock, 1)
        await _rep(core, clock, 2)
        core.db.down = True
        with pytest.raises(Unavailable):
            await _rep(core, clock, 3)
        _postgres_back(core, clock)
        await _rep(core, clock, 3)  # vision resends the rep core answered 503
        assert not core.dirty and core.view()["db_ok"] is True and core.view()["db_problem"] is None
        await _rep(core, clock, 3)  # ... and once more (a late answer): a duplicate
        await _rep(core, clock, 4)
        assert _sets(core) == [(1, 4, True)]
        assert await _stored(core.db) == [(4, 4, 4)]
    finally:
        await core.db.dispose()


async def test_core_restarted_after_a_mid_set_outage_saves_the_next_reps(db_url):
    clock = Clock()
    core = await _squat(db_url, clock)
    await _rep(core, clock, 1)
    await _rep(core, clock, 2)
    core.db.down = True
    with pytest.raises(Unavailable):
        await _rep(core, clock, 3)
    _postgres_back(core, clock)
    await _rep(core, clock, 3)
    await core.db.dispose()
    again = await _core(db_url, clock)  # core restarts
    try:
        assert _sets(again) == [(1, 3, True)]
        await _rep(again, clock, 4)
        await _rep(again, clock, 5)
        assert _sets(again) == [(1, 5, True)]
        assert await _stored(again.db) == [(5, 5, 5)]
    finally:
        await again.db.dispose()


async def test_an_outage_on_the_first_rep_of_a_set_opens_the_set_when_it_is_resent(db_url):
    clock = Clock()
    core = await _squat(db_url, clock)
    try:
        core.db.down = True
        with pytest.raises(Unavailable):
            await _rep(core, clock, 1)
        assert core.view()["state"] == "active" and _sets(core) == []
        _postgres_back(core, clock)
        await _rep(core, clock, 1)
        await _rep(core, clock, 2)
        assert _sets(core) == [(1, 2, True)]
        assert await _stored(core.db) == [(2, 2, 2)]
    finally:
        await core.db.dispose()


async def test_a_command_during_the_outage_changes_nothing(db_url):
    clock = Clock()
    core = await _squat(db_url, clock)
    try:
        await _rep(core, clock, 1)
        core.db.down = True
        with pytest.raises(Unavailable):
            await core.select_exercise("deadlift")
        assert core.view()["exercise"]["slug"] == "squat" and _sets(core) == [(1, 1, True)]
        await core.link.flush()
        assert ("active", "deadlift") not in core.link.client.modes()
        core.db.down = False
        await _rep(core, clock, 2)  # the squat set goes on
        assert _sets(core) == [(1, 2, True)]
    finally:
        await core.db.dispose()


async def test_the_ticker_recovers_once_postgres_is_back(db_url):
    clock = Clock()
    core = await _squat(db_url, clock)
    try:
        await _rep(core, clock, 1)
        core.db.down = True
        with pytest.raises(Unavailable):
            await _rep(core, clock, 2)
        with pytest.raises(Unavailable):
            await core.tick()
        _postgres_back(core, clock)
        await core.tick()
        assert not core.dirty
    finally:
        await core.db.dispose()


async def test_while_dirty_core_tries_postgres_at_most_once_every_5_s(db_url):
    """A frozen Postgres can take seconds to fail each reload, which holds the lock: in between tries, everything is
    answered Unavailable at once, without touching the database."""
    clock = Clock()
    core = await _squat(db_url, clock)
    try:
        await _rep(core, clock, 1)
        core.db.down = True
        with pytest.raises(Unavailable):
            await _rep(core, clock, 2)  # the save and the reload fail: tried at T0 + 16.05
        failed = clock.t
        tries = []
        down = core.db.sessions

        def counted():
            tries.append(clock.t)
            return down()

        core.db.sessions = counted
        for dt in (0.0, 1.0, 4.9):
            clock.t = failed + dt
            with pytest.raises(Unavailable):
                await core.tick()
            with pytest.raises(Unavailable):
                await core.set_weight(80, "dashboard")
        assert tries == []
        clock.t = failed + 5.0
        with pytest.raises(Unavailable):
            await core.tick()  # tries again, and fails
        with pytest.raises(Unavailable):
            await core.end_set()  # ... so the next try is 5 s from now
        assert tries == [failed + 5.0]
        core.db.down = False
        clock.t = failed + 9.9
        with pytest.raises(Unavailable):
            await core.tick()
        assert core.dirty
        clock.t = failed + 10.0
        await core.tick()
        assert not core.dirty and tries[-1] == failed + 10.0
    finally:
        core.db.down = False
        await core.db.dispose()


async def test_a_restore_takes_rep_positions_and_counts_from_the_rep_rows(db_url):
    """A database an older core left inconsistent (rows at positions 1, 2 and 4; sets.reps 4): the next rep goes to
    position 5, and the set counts the rows it has."""
    clock = Clock()
    core = await _squat(db_url, clock)
    for n in (1, 2, 3, 4):
        await _rep(core, clock, n)
    await core.db.dispose()
    db = Database(db_url)
    async with db.sessions() as s, s.begin():
        await s.execute(text("DELETE FROM reps WHERE position = 3"))
    await db.dispose()
    again = await _core(db_url, clock)
    try:
        assert _sets(again) == [(1, 3, True)]
        restored = await store.load_open(again.db, CATALOGUE)
        assert restored.open_set.n_events == 4
        await _rep(again, clock, 5)
        assert _sets(again) == [(1, 4, True)]
        assert await _stored(again.db) == [(4, 4, 5)]
    finally:
        await again.db.dispose()


async def _vision_restarts(core, clock):
    """Vision restarted mid-set: its mode event, then a new counter whose set numbers start at 1 again."""
    clock.t = T0 + 30
    await core.vision_event(parse_event({"type": "mode", "t": T0 + 30, "mode": "active", "exercise": "squat"}))


async def _new_rep(core, clock, n):
    """A rep of vision's new counter (after it restarted): set 1, count n."""
    clock.t = T0 + 40 + 3 * n + 0.05
    await core.vision_event(parse_event(rep(T0 + 40 + 3 * n, set=1, count=n)))


async def test_a_failed_save_after_a_vision_restart_keeps_the_new_counters_reps(db_url):
    """The reload after a failed save must not bring back vision's old set number and counts: the mode event's reset
    is stored, so the new counter's set 1, counts 1, 2, 3 are not taken for resends of the old set 1 (count 5)."""
    clock = Clock()
    core = await _squat(db_url, clock)
    try:
        for n in (1, 2, 3, 4, 5):
            await _rep(core, clock, n)
        await _vision_restarts(core, clock)
        real, calls = core.db.sessions, []

        def blip():  # the save fails once (a Postgres blip); the reload after it works
            calls.append(1)
            if len(calls) == 1:
                raise ConnectionRefusedError("blip (test)")
            return real()

        core.db.sessions = blip
        with pytest.raises(Unavailable):
            await _new_rep(core, clock, 1)
        assert not core.dirty
        core.db.sessions = real
        for n in (1, 2, 3):  # vision resends rep 1, then counts 2 and 3
            await _new_rep(core, clock, n)
        assert _sets(core) == [(1, 8, True)]
        assert await _stored(core.db) == [(8, 8, 8)]
    finally:
        await core.db.dispose()


async def test_core_restarted_after_a_vision_restart_keeps_the_new_counters_reps(db_url):
    clock = Clock()
    core = await _squat(db_url, clock)
    for n in (1, 2, 3, 4, 5):
        await _rep(core, clock, n)
    await _vision_restarts(core, clock)
    await core.db.dispose()
    again = await _core(db_url, clock)  # core restarts before the new counter's first rep
    try:
        for n in (1, 2, 3):
            await _new_rep(again, clock, n)
        assert _sets(again) == [(1, 8, True)]
        assert await _stored(again.db) == [(8, 8, 8)]
    finally:
        await again.db.dispose()


async def test_ending_after_a_long_outage_finds_the_session_timed_out(db_url):
    """Postgres was down for hours with core running (dirty): when it is back, the first thing to reach core is the
    phone ending the workout, before a tick. The reload brings back a session idle past its timeout: it ends as a
    timeout at its last activity, not as ended by the app hours later."""
    clock = Clock()
    core = await _squat(db_url, clock)
    try:
        await _rep(core, clock, 1)  # the last activity Postgres has: rep 1's time, T0 + 13
        core.db.down = True
        with pytest.raises(Unavailable):
            await _rep(core, clock, 2)
        clock.t += 3 * 3600
        core.db.down = False
        ended = (await core.end_session("app"))["ended_session"]
        assert ended["ended_reason"] == "timeout" and ended["ended_at"] == iso(T0 + 13)
    finally:
        await core.db.dispose()


def test_unavailable_is_a_503(stack):
    stack.post("/sessions", status=201)
    stack.post("/sessions/current/exercise", {"slug": "squat"})
    real = stack.core.db.sessions

    def down():
        raise ConnectionRefusedError("Postgres is down (test)")

    stack.core.db.sessions = down
    answer = stack.post("/sessions/current/exercise", {"slug": "deadlift"}, status=503)
    assert answer["db_problem"] == "offline"  # the dashboard's "Database offline — nothing changed"
    assert stack.post("/internal/vision/events", rep(T0 + 12), status=503)["db_problem"] == "offline"
    assert stack.state()["db_ok"] is False and stack.state()["db_problem"] == "offline" and stack.state()["sets"] == []
    stack.core.db.sessions = real
    stack.event(rep(T0 + 12), at=T0 + 12.05 + RECOVER_EVERY_S)
    assert stack.state()["db_ok"] is True and stack.state()["db_problem"] is None
    assert stack.state()["sets"][0]["reps"] == 1


class _PgError(Exception):
    """A DBAPI error as SQLAlchemy's asyncpg dialect adapts it: it carries the SQLSTATE."""

    def __init__(self, sqlstate: str) -> None:
        super().__init__(f"SQLSTATE {sqlstate}")
        self.sqlstate = sqlstate


def _dbapi(cls, sqlstate="XX000", invalidated=False):
    return cls("INSERT ...", {}, _PgError(sqlstate), connection_invalidated=invalidated)


@pytest.mark.parametrize(("error", "offline"), [
    (ConnectionRefusedError("Connect call failed"), True),  # asyncpg, connecting to a stopped Postgres
    (TimeoutError(), True),  # asyncpg's command_timeout, or the connect timeout
    (sa_exc.TimeoutError("QueuePool limit reached"), True),  # no pooled connection within pool_timeout
    (_dbapi(sa_exc.OperationalError), True),
    (_dbapi(sa_exc.InterfaceError), True),
    (_dbapi(sa_exc.DBAPIError, invalidated=True), True),  # the connection was closed in the middle of the save
    (_dbapi(sa_exc.DBAPIError, "57014"), True),  # statement_timeout
    (_dbapi(sa_exc.DBAPIError, "57P01"), True),  # admin shutdown
    (_dbapi(sa_exc.DBAPIError, "08006"), True),  # connection failure
    (_dbapi(sa_exc.DBAPIError, "53300"), True),  # too many connections
    (_dbapi(sa_exc.DBAPIError, "58030"), True),  # I/O error: the disk failed under Postgres
    (_dbapi(sa_exc.DBAPIError, "58000"), True),  # system error
    (_dbapi(sa_exc.IntegrityError, "23505"), False),  # a duplicate key: a bug, not an outage
    (_dbapi(sa_exc.DBAPIError, "22P02"), False),  # bad data (asyncpg's DataError comes as a plain DBAPIError)
    (_dbapi(sa_exc.DataError, "22003"), False),
    (_dbapi(sa_exc.ProgrammingError, "42P01"), False),
    (ValueError("not a database error"), False),
])  # fmt: skip
def test_only_an_unreachable_or_timed_out_database_counts_as_offline(error, offline):
    assert database_offline(error) is offline


async def test_a_save_postgres_refuses_reloads_the_workout_and_is_not_an_outage(db_url):
    """A duplicate rep id (a bug's IntegrityError): the workout is reloaded from Postgres, nothing runs ahead of it,
    the answer is DatabaseFailed (500, not 503: Postgres is up), and core is not dirty."""
    clock = Clock()
    issued, repeat = [], []

    def new_id():
        issued.append(issued[-1] if repeat and issued else uuid.uuid4())
        return issued[-1]

    core = Core(FlakyDatabase(db_url), VisionLink(FakeVision()), Hub(), CATALOGUE, clock=clock, version="test",
                new_id=new_id)  # fmt: skip
    await core.start()
    try:
        await core.start_session()
        await core.select_exercise("squat")
        await _rep(core, clock, 1)
        repeat.append(True)  # the next rep row gets rep 1's id
        with pytest.raises(DatabaseFailed, match="IntegrityError"):
            await _rep(core, clock, 2)
        assert not core.dirty and core.view()["db_ok"] is True
        assert _sets(core) == [(1, 1, True)]
        repeat.clear()
        await _rep(core, clock, 2)  # vision resends it (5xx), and now it saves
        assert _sets(core) == [(1, 2, True)]
        assert await _stored(core.db) == [(2, 2, 2)]
    finally:
        await core.db.dispose()


def test_a_save_postgres_refuses_is_a_500_with_its_reason(stack, monkeypatch):
    stack.post("/sessions", status=201)
    stack.post("/sessions/current/exercise", {"slug": "squat"})
    stack.event(rep(T0 + 12), at=T0 + 12.05)  # a set is open: a weight is saved with it

    async def refused(db, effects, fast=False):
        raise _dbapi(sa_exc.IntegrityError, "23505")

    monkeypatch.setattr(store, "apply", refused)
    answer = stack.post("/sessions/current/weight", {"kg": 80, "source": "dashboard"}, status=500)
    assert "IntegrityError" in answer["detail"] and "nothing was changed" in answer["detail"]
    assert stack.state()["db_ok"] is True and stack.state()["db_problem"] is None
    assert stack.state()["sets"][0]["weight_kg"] != 80


def test_the_state_says_the_database_refused_when_it_is_up_but_refuses_the_save_and_the_reload(stack, monkeypatch):
    """db_ok false is not always an outage: when Postgres refuses the save and the reload after it, core is dirty and
    the state's db_problem is "refused" (the dashboard: "Database refused a save"), not "offline". The answer is a
    503 all the same (NotApplied): core's state is not known to match Postgres, so it is not this change's refusal."""
    stack.post("/sessions", status=201)
    stack.post("/sessions/current/exercise", {"slug": "squat"})
    stack.event(rep(T0 + 12), at=T0 + 12.05)

    async def refused(*args, **kwargs):
        raise _dbapi(sa_exc.ProgrammingError, "42P01")

    monkeypatch.setattr(store, "apply", refused)
    monkeypatch.setattr(store, "load_open", refused)
    answer = stack.post("/sessions/current/weight", {"kg": 80, "source": "dashboard"}, status=503)
    assert "the database refused it: ProgrammingError" in answer["detail"]
    assert answer["db_problem"] == "refused"  # as the state says: the dashboard's "Database not saving"
    assert stack.state()["db_ok"] is False and stack.state()["db_problem"] == "refused"
    monkeypatch.undo()
    stack.clock.t += RECOVER_EVERY_S
    stack.post("/sessions/current/weight", {"kg": 80, "source": "dashboard"})
    assert stack.state()["db_ok"] is True and stack.state()["db_problem"] is None


def _dirty_with_a_refusal(stack, monkeypatch):
    """A set is open; then Postgres refuses the weight's save and the reload after it: core is dirty, its reload
    refused (not an outage)."""
    stack.post("/sessions", status=201)
    stack.post("/sessions/current/exercise", {"slug": "squat"})
    stack.event(rep(T0 + 12), at=T0 + 12.05)

    async def refused(*args, **kwargs):
        raise _dbapi(sa_exc.ProgrammingError, "42P01")

    monkeypatch.setattr(store, "apply", refused)
    monkeypatch.setattr(store, "load_open", refused)
    return stack.client.request("POST", "/sessions/current/weight", json={"kg": 80, "source": "dashboard"},
                                headers={"Authorization": f"Bearer {TOKEN}"})  # fmt: skip


def test_while_core_is_dirty_with_a_refused_reload_every_event_is_a_503_and_kept_by_vision(stack, monkeypatch):
    """Vision drops an event after a few 500s: while core is dirty nothing was tried for the event itself, so the
    answer is NotApplied (503, retried for as long as it lasts), both in between tries and when a new try of the
    reload is refused again. The reload's own failure stays classified: the state still says "refused"."""
    assert _dirty_with_a_refusal(stack, monkeypatch).status_code == 503
    assert stack.core.dirty
    stack.event(rep(T0 + 15, count=2), at=T0 + 15.05, status=503)  # within RECOVER_EVERY_S: the stored answer
    stack.post("/sessions/current/set/end", status=503)
    stack.clock.t += RECOVER_EVERY_S
    stack.event(rep(T0 + 15, count=2), status=503)  # a new try of the reload, refused again
    assert stack.core.reload_tried == stack.clock.t
    assert type(stack.core.reload_failed) is DatabaseFailed
    assert stack.state()["db_ok"] is False and stack.state()["db_problem"] == "refused"


def test_a_timed_out_session_postgres_will_not_end_answers_503_and_the_state_says_refused(stack, monkeypatch):
    """The session's timeout is due and Postgres refuses the save that ends it (the reload after it works: core is
    not dirty). Every command and event must end it first, so none of them was tried: a 503 (NotApplied, which vision
    keeps retrying), not a 500 that would make it drop the reps. The bar shows it: db_ok false, "refused"."""
    stack.post("/sessions", status=201)
    stack.post("/sessions/current/exercise", {"slug": "squat"})
    stack.event(rep(T0 + 12), at=T0 + 12.05)
    stack.clock.t += stack.core.timing.idle_timeout_s + 1

    async def refused(db, effects, fast=False):
        raise _dbapi(sa_exc.IntegrityError, "23505")

    monkeypatch.setattr(store, "apply", refused)
    answer = stack.post("/internal/vision/events", rep(T0 + 15, count=2), status=503)
    assert answer["detail"].startswith("could not end the timed-out session first: ")
    assert "IntegrityError" in answer["detail"] and answer["db_problem"] == "refused"
    stack.post("/sessions", status=503)
    stack.post("/sessions/current/end", status=503)
    with pytest.raises(NotApplied):
        stack.client.portal.call(stack.core.tick)
    assert not stack.core.dirty
    assert stack.state()["db_ok"] is False and stack.state()["db_problem"] == "refused"
    monkeypatch.undo()
    stack.tick(stack.clock.t + RECOVER_EVERY_S)  # Postgres takes it now: the session ends as a timeout
    assert stack.state()["session"] is None
    assert stack.state()["db_ok"] is True and stack.state()["db_problem"] is None


def test_an_outage_after_a_refused_end_answers_503_with_the_states_db_problem(stack, monkeypatch):
    """Postgres refused the save that ends a timed-out session (the state says "refused"), then the next try fails
    with an outage: the 503's db_problem is the state's, whichever it is, so the dashboard's message and its bar
    agree."""
    stack.post("/sessions", status=201)
    stack.post("/sessions/current/exercise", {"slug": "squat"})
    stack.event(rep(T0 + 12), at=T0 + 12.05)
    stack.clock.t += stack.core.timing.idle_timeout_s + 1

    async def refused(db, effects, fast=False):
        raise _dbapi(sa_exc.IntegrityError, "23505")

    async def disk_full(db, effects, fast=False):
        raise _dbapi(sa_exc.DBAPIError, "53100")

    monkeypatch.setattr(store, "apply", refused)
    assert stack.post("/internal/vision/events", rep(T0 + 15, count=2), status=503)["db_problem"] == "refused"
    monkeypatch.setattr(store, "apply", disk_full)
    stack.clock.t += RECOVER_EVERY_S
    answer = stack.post("/internal/vision/events", rep(T0 + 15, count=2), status=503)
    assert answer["db_problem"] == stack.state()["db_problem"] == "offline"  # the last failure


@pytest.mark.parametrize("sqlstate", ["53100", "58P01"])  # disk full; a file Postgres needs is gone
async def test_an_outage_that_fails_every_save_while_reloads_work_shows_offline_until_a_save_works(
    db_url, monkeypatch, sqlstate
):
    """The disk under Postgres is full (53100), or a file it needs is gone (58P01): every INSERT fails, the SELECT
    reload works, so core is not dirty. Each rep is answered 503 (vision keeps it) and the bar must say so: db_ok
    false, "offline", until a save works."""
    clock = Clock()
    core = await _squat(db_url, clock)
    try:
        await _rep(core, clock, 1)
        real = store.apply

        async def failing(db, effects, fast=False):
            raise _dbapi(sa_exc.DBAPIError, sqlstate)

        monkeypatch.setattr(store, "apply", failing)
        for _ in range(3):
            clock.t += 3
            with pytest.raises(Unavailable):
                await _rep(core, clock, 2)
        assert not core.dirty and _sets(core) == [(1, 1, True)]
        assert core.view()["db_ok"] is False and core.view()["db_problem"] == "offline"
        monkeypatch.setattr(store, "apply", real)
        await _rep(core, clock, 2)  # vision's resend: the disk has room again
        assert _sets(core) == [(1, 2, True)]
        assert core.view()["db_ok"] is True and core.view()["db_problem"] is None
    finally:
        await core.db.dispose()


@pytest.mark.parametrize("sqlstate", ["23505", "53100"])  # refused (a duplicate key); an outage (the disk is full)
async def test_a_restart_after_the_timeout_whose_end_fails_never_tells_vision_to_resume(db_url, monkeypatch, sqlstate):
    """core was down for longer than the session's timeout, and Postgres does not take the save that ends it (the
    reload after it works). Vision is not told `active`, nor to record the open set, neither by start() nor by the
    ticks that try the end again: it is switched off, and the session ends when Postgres takes it."""
    clock = Clock()
    first = await _squat(db_url, clock)
    await _rep(first, clock, 1)
    await first.db.dispose()
    clock.t += 3 * 3600

    async def failing(db, effects, fast=False):
        raise _dbapi(sa_exc.IntegrityError if sqlstate == "23505" else sa_exc.DBAPIError, sqlstate)

    monkeypatch.setattr(store, "apply", failing)
    fake = FakeVision()
    fake.mode, fake.exercise = "active", "squat"  # vision kept running while core was down
    core = Core(Database(db_url), VisionLink(fake), Hub(), CATALOGUE, clock=clock, version="test")
    try:
        await core.start()
        for _ in range(3):
            await core.link.flush()
            await core.link.check()
            await core.link.flush()
            clock.t += RECOVER_EVERY_S
            with pytest.raises(Unavailable):
                await core.tick()
        await core.link.flush()
        assert fake.modes() == [("off", None)] and fake.of("record_start") == []
        assert core.view()["db_ok"] is False and core.view()["db_problem"] == (
            "refused" if sqlstate == "23505" else "offline"
        )
        monkeypatch.undo()
        clock.t += RECOVER_EVERY_S
        await core.tick()
        assert core.view()["state"] == "idle" and core.ended[0]["ended_reason"] == "timeout"
        assert core.view()["db_ok"] is True
    finally:
        await core.db.dispose()


async def test_postgres_back_after_the_sessions_timeout_does_not_tell_vision_to_resume_it(db_url):
    """Postgres was down for longer than the session's timeout, with core running (dirty): the reload that finds it
    back does not resend the open set's record_start (nor `active`) before the session ends."""
    clock = Clock()
    core = await _squat(db_url, clock)
    try:
        await _rep(core, clock, 1)
        await core.link.flush()
        sent = len(core.link.client.commands)
        core.db.down = True
        with pytest.raises(Unavailable):
            await _rep(core, clock, 2)
        clock.t += 3 * 3600
        core.db.down = False
        await core.tick()
        await core.link.flush()
        assert core.view()["state"] == "idle" and core.ended[0]["ended_reason"] == "timeout"
        later = core.link.client.commands[sent:]
        assert [c.get("command") or c["mode"] for c in later] == ["record_stop", "off"]
    finally:
        await core.db.dispose()


async def test_saves_failing_again_and_again_mid_set_queue_the_sets_record_start_once(db_url, monkeypatch):
    """Every failed save whose reload works resends the restored open set's record_start (a crash may have lost it):
    while vision is unreachable, one identical to a command still queued is not queued again, so the queue stays
    bounded however long it lasts."""
    clock = Clock()
    core = await _squat(db_url, clock)
    try:
        await _rep(core, clock, 1)
        await core.link.flush()
        core.link.client.down = True

        async def disk_full(db, effects, fast=False):
            raise _dbapi(sa_exc.DBAPIError, "53100")

        monkeypatch.setattr(store, "apply", disk_full)
        for _ in range(5):
            clock.t += 3
            with pytest.raises(Unavailable):
                await _rep(core, clock, 2)
        assert [c.get("command") for c in core.link._fifo] == ["record_start"]
    finally:
        await core.db.dispose()


def _reload_logs(caplog):
    return [(r.levelname, r.getMessage(), r.exc_info and r.exc_info[1]) for r in caplog.records
            if r.getMessage().startswith("reloading")]  # fmt: skip


async def test_why_the_reload_failed_is_logged_once_per_new_failure(db_url, caplog):
    """The reload's own error is logged: with the error where the save failed, then at WARNING by _recover only when
    the failure is not the one logged last, so a lasting outage is not logged every RECOVER_EVERY_S."""
    clock = Clock()
    core = await _squat(db_url, clock)
    try:
        await _rep(core, clock, 1)
        caplog.set_level(logging.DEBUG, logger="gymcore")
        core.db.down = True
        with pytest.raises(Unavailable):
            await _rep(core, clock, 2)
        [(level, _, exc)] = _reload_logs(caplog)
        assert level == "ERROR" and isinstance(exc, ConnectionRefusedError)
        for _ in range(3):  # the same failure again: not logged again
            clock.t = core.reload_tried + RECOVER_EVERY_S
            with pytest.raises(NotApplied):
                await core.tick()
        assert len(_reload_logs(caplog)) == 1

        def frozen():
            raise TimeoutError("Postgres does not answer (test)")

        core.db.sessions = frozen
        for _ in range(3):  # a new failure: logged once
            clock.t = core.reload_tried + RECOVER_EVERY_S
            with pytest.raises(NotApplied):
                await core.tick()
        assert [(lvl, "Postgres does not answer (test)" in msg) for lvl, msg, _ in _reload_logs(caplog)[1:]] == [
            ("WARNING", True)
        ]
    finally:
        core.db.down = False
        await core.db.dispose()


async def _ticker(core, ticks):
    """Run the real ticker (no pause between ticks) until core.tick has been called `ticks` times; returns how many
    times it was called before the ticker stopped."""
    real, calls, done = core.tick, [], asyncio.Event()

    async def counted():
        calls.append(1)
        try:
            await real()
        finally:
            if len(calls) >= ticks:
                done.set()

    core.tick = counted
    task = asyncio.create_task(run_ticker(core, every=0))
    try:
        await asyncio.wait_for(done.wait(), 5)
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
        core.tick = real
    return len(calls)


def _errors(caplog):
    return [(r.getMessage(), r.exc_info is not None) for r in caplog.records if r.levelno >= logging.ERROR]


async def _timed_out_session_postgres_refuses(db_url, clock, monkeypatch):
    """A session whose 20-minute timeout is due, and Postgres refusing (not an outage) every save."""
    core = await _squat(db_url, clock)
    clock.t += core.timing.idle_timeout_s + 1

    async def refused(db, effects, fast=False):
        raise _dbapi(sa_exc.IntegrityError, "23505")

    monkeypatch.setattr(store, "apply", refused)
    return core


class _Screen:
    """A hub client that counts the states it is pushed."""

    cameras = ()

    def __init__(self) -> None:
        self.pushed = 0

    def push_state(self, text: str) -> None:
        self.pushed += 1

    def push_preview(self, camera: str, jpeg: bytes) -> None:
        pass

    def close(self) -> None:
        pass


async def test_a_refused_end_is_tried_again_at_most_once_every_5_s_and_logged_once_per_new_failure(
    db_url, monkeypatch, caplog
):
    """Postgres refuses the save that ends a timed-out session (the reload after it works). Like a reload while
    dirty, it is tried again at most once every RECOVER_EVERY_S: in between every tick, command and event is
    answered NotApplied at once, without touching Postgres, broadcasting or logging. Its failure is logged with its
    traceback when it is new, not on every try."""
    clock, real_apply = Clock(), store.apply
    core = await _timed_out_session_postgres_refuses(db_url, clock, monkeypatch)
    tries, reloads = [], []
    refused, real_load = store.apply, store.load_open

    async def apply(db, effects, fast=False):
        tries.append(clock.t)
        await refused(db, effects, fast)

    async def load_open(db, catalogue):
        reloads.append(clock.t)
        return await real_load(db, catalogue)

    monkeypatch.setattr(store, "apply", apply)
    monkeypatch.setattr(store, "load_open", load_open)
    screen = _Screen()
    core.hub.add(screen)
    try:
        caplog.set_level(logging.INFO, logger="gymcore")
        with pytest.raises(NotApplied, match="could not end the timed-out session first"):
            await core.tick()
        assert len(tries) == len(reloads) == 1 and core.view()["db_problem"] == "refused"
        pushed, logged = screen.pushed, _errors(caplog)
        assert [tb for m, tb in logged if m.startswith("saving")] == [True]
        assert await _ticker(core, 5) >= 5  # the ticker, with no time passing
        clock.t += RECOVER_EVERY_S - 0.1
        for call in (core.set_weight(80, "dashboard"), core.vision_event(parse_event(rep(T0 + 15, count=2)))):
            with pytest.raises(NotApplied) as answer:
                await call
            assert answer.value.problem == "refused" and "IntegrityError" in str(answer.value)
        assert len(tries) == len(reloads) == 1 and screen.pushed == pushed and _errors(caplog) == logged
        clock.t += 0.1
        with pytest.raises(NotApplied):
            await core.tick()
        assert len(tries) == len(reloads) == 2 and _errors(caplog) == logged  # the same failure: not logged again

        async def other(db, effects, fast=False):
            tries.append(clock.t)
            raise _dbapi(sa_exc.DataError, "22003")

        monkeypatch.setattr(store, "apply", other)
        for _ in range(3):
            clock.t += RECOVER_EVERY_S
            with pytest.raises(NotApplied):
                await core.tick()
        assert len(tries) == 5
        assert [tb for m, tb in _errors(caplog) if m.startswith("saving")] == [True, True]  # a new one: once
        assert len(_errors(caplog)) == 2  # and nothing else: no "tick failed"
        monkeypatch.setattr(store, "apply", real_apply)  # Postgres takes it now
        clock.t += RECOVER_EVERY_S
        await core.tick()
        assert core.view()["state"] == "idle" and core.view()["db_ok"] is True
    finally:
        await core.db.dispose()


async def test_the_ticker_logs_no_traceback_per_tick_while_core_is_dirty_with_a_refusal(db_url, monkeypatch, caplog):
    """The save fails and so does the reload, both refused (DatabaseFailed): core is dirty and every tick answers
    NotApplied (503); the failure is logged where it happened, once, not once a tick."""
    clock = Clock()
    core = await _timed_out_session_postgres_refuses(db_url, clock, monkeypatch)

    async def unreadable(db, catalogue):
        raise _dbapi(sa_exc.ProgrammingError, "42P01")

    monkeypatch.setattr(store, "load_open", unreadable)
    try:
        caplog.set_level(logging.INFO, logger="gymcore")
        with pytest.raises(NotApplied, match="the database refused it"):
            await core.tick()
        assert core.dirty and type(core.reload_failed) is DatabaseFailed
        assert core.view()["db_problem"] == "refused"
        logged = _errors(caplog)
        assert [m.split(" ")[0] for m, _ in logged] == ["saving", "reloading"]
        assert await _ticker(core, 5) >= 5
        assert _errors(caplog) == logged
    finally:
        await core.db.dispose()


async def _disk_full(db, effects, fast=False):
    raise _dbapi(sa_exc.DBAPIError, "53100")


def test_a_dashboard_command_failing_with_an_outage_is_its_own_503_and_leaves_no_stale_alert(stack, monkeypatch):
    """No session open; the disk is full when the person presses start: the 503 tells them ("offline", the toast),
    but nothing tries it again by itself, so the bar is not left saying "offline" once Postgres takes writes again
    (review of fix 67e: 119 ticks over 2 minutes still said db_ok false)."""
    monkeypatch.setattr(store, "apply", _disk_full)
    assert stack.post("/sessions", status=503)["db_problem"] == "offline"
    assert stack.core.save_failed is None
    monkeypatch.undo()
    for i in range(1, 120):
        stack.tick(T0 + i)
    assert stack.state()["db_ok"] is True and stack.state()["db_problem"] is None


async def _offline_after_a_lost_rep(db_url, clock, monkeypatch):
    """A rep fails with a full disk (the reload works), and vision restarts, losing it: nothing resends it."""
    core = await _squat(db_url, clock)
    monkeypatch.setattr(store, "apply", _disk_full)
    with pytest.raises(Unavailable):
        await _rep(core, clock, 1)
    monkeypatch.undo()
    assert core.view()["db_ok"] is False and core.view()["db_problem"] == "offline"
    return core


def _count_probes(monkeypatch, fail=False):
    calls, real = [], store.probe_write

    async def probe(db):
        calls.append(1)
        if fail:
            raise _dbapi(sa_exc.DBAPIError, "53100")
        await real(db)

    monkeypatch.setattr(store, "probe_write", probe)
    return calls


async def test_the_ticker_clears_offline_once_a_test_write_works_with_no_resend(db_url, monkeypatch):
    """save_failed set by an event vision never resends expires: while it is set, the ticker tries a write that is
    rolled back, at most once every RECOVER_EVERY_S, and the state is db_ok once one works."""
    clock = Clock()
    core = await _offline_after_a_lost_rep(db_url, clock, monkeypatch)
    try:
        failed_at = clock.t
        probes = _count_probes(monkeypatch)
        while clock.t < failed_at + RECOVER_EVERY_S - 1:
            clock.t += 1
            await core.tick()
        assert probes == [] and core.view()["db_problem"] == "offline"  # the failed save was the last try
        clock.t = failed_at + RECOVER_EVERY_S
        await core.tick()
        assert probes == [1] and core.view()["db_ok"] is True and core.view()["db_problem"] is None
        for _ in range(10):
            clock.t += 1
            await core.tick()
        assert probes == [1]  # nothing to probe while saves are fine
        assert await _stored(core.db) == []  # the test write left nothing behind
    finally:
        await core.db.dispose()


async def test_a_test_write_that_fails_keeps_offline_and_is_tried_at_most_once_every_5_s(db_url, monkeypatch):
    clock = Clock()
    core = await _offline_after_a_lost_rep(db_url, clock, monkeypatch)
    try:
        failed_at = clock.t
        probes = _count_probes(monkeypatch, fail=True)
        tried = []
        for i in range(1, 23):  # ticks a second apart, and some in between
            for dt in (0.0, 0.4):
                clock.t = failed_at + i + dt
                n = len(probes)
                await core.tick()
                if len(probes) > n:
                    tried.append(clock.t - failed_at)
        assert tried == [5.0, 10.0, 15.0, 20.0]
        assert core.view()["db_ok"] is False and core.view()["db_problem"] == "offline"
        monkeypatch.undo()
        probes = _count_probes(monkeypatch)
        clock.t = failed_at + 25
        await core.tick()
        assert probes == [1] and core.view()["db_ok"] is True
    finally:
        await core.db.dispose()


async def test_the_broadcast_says_db_ok_when_the_test_write_works(db_url, monkeypatch):
    clock = Clock()
    core = await _offline_after_a_lost_rep(db_url, clock, monkeypatch)
    pushed = []
    core.hub.clients = {object()}
    core.hub.push_state = pushed.append
    try:
        clock.t += RECOVER_EVERY_S
        await core.tick()
        assert json.loads(pushed[-1])["state"]["db_ok"] is True
    finally:
        await core.db.dispose()


async def test_a_test_write_is_a_real_write_and_is_rolled_back(db_url):
    """The probe proves writes work: a lock that blocks INSERTs but not reads (SHARE) makes it fail, where SELECT 1
    would pass; and it leaves no row behind."""
    db = Database(db_url, command_timeout=0.5)
    try:
        await store.probe_write(db)
        async with db.sessions() as s:
            assert (await s.execute(select(func.count()).select_from(SessionRow))).scalar_one() == 0
        async with db.sessions() as s, s.begin():
            await s.execute(text("LOCK TABLE sessions IN SHARE MODE"))
            with pytest.raises(Exception) as caught:
                await store.probe_write(db)
            assert database_offline(caught.value)  # timed out: a 503-class failure, like a full disk's
    finally:
        await db.dispose()
