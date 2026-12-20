import json

import pytest
from sqlalchemy import text

from gymcore import store
from gymcore.db import Database
from gymcore.hub import Hub
from gymcore.service import Core, DatabaseFailed
from gymcore.timeutil import iso
from gymcore.vision_events import parse_event
from gymcore.vision_link import VisionLink
from gymcore.workout import NoSession

from fakes import CATALOGUE, T0, Clock, FakeVision, rep, set_idle

pytestmark = pytest.mark.db


class Screen:
    """A hub client that keeps what it is sent."""

    cameras = ("side",)

    def __init__(self) -> None:
        self.states: list[dict] = []

    def push_state(self, text: str) -> None:
        self.states.append(json.loads(text)["state"])

    def push_preview(self, camera: str, jpeg: bytes) -> None:
        pass

    def close(self) -> None:
        pass


async def _core(db_url, clock=None, fake=None):
    fake, hub = fake or FakeVision(), Hub()
    core = Core(Database(db_url), VisionLink(fake), hub, CATALOGUE, clock=clock or Clock(), version="test")
    await core.start()
    screen = Screen()
    hub.add(screen)
    return core, fake, screen


async def test_a_command_is_saved_sent_to_vision_and_broadcast(db_url):
    core, fake, screen = await _core(db_url)
    try:
        view, created = await core.start_session()
        assert created and view["state"] == "watching" and view["version"] == "test"
        await core.select_exercise("squat")
        assert screen.states[-1]["exercise"]["slug"] == "squat"
        assert await core.link.flush()
        assert fake.modes() == [("watching", None), ("active", "squat")]
        assert screen.states[-1]["vision"]["mode"] == "active"  # the link reports what it sent
        restored = await store.load_open(core.db, CATALOGUE)
        assert restored.block.exercise.slug == "squat"
        assert (await core.start_session())[1] is False
    finally:
        await core.db.dispose()


async def test_rep_events_are_saved_and_shown(db_url):
    clock = Clock()
    core, fake, screen = await _core(db_url, clock)
    try:
        await core.start_session()
        await core.select_exercise("squat")
        clock.t = T0 + 12.05
        await core.vision_event(parse_event(rep(T0 + 12)))
        assert screen.states[-1]["state"] == "set" and screen.states[-1]["sets"][0]["reps"] == 1
        restored = await store.load_open(core.db, CATALOGUE)
        assert restored.open_set.reps == 1
        await core.link.flush()
        assert fake.of("record_start")[0]["t_from"] == T0 + 5.0
    finally:
        await core.db.dispose()


async def test_camera_events_only_update_the_vision_status(db_url):
    core, fake, screen = await _core(db_url)
    try:
        await core.vision_event(parse_event({"type": "camera", "t": T0, "camera": "front", "status": "no_frames",
                                             "message": "no packets"}))  # fmt: skip
        assert screen.states[-1]["vision"]["cameras"]["front"]["status"] == "no_frames"
        assert screen.states[-1]["state"] == "idle"
    finally:
        await core.db.dispose()


async def _mid_set(db_url, clock):
    core, _, _ = await _core(db_url, clock)
    await core.start_session()
    await core.select_exercise("squat")
    clock.t = T0 + 12.05
    await core.vision_event(parse_event(rep(T0 + 12)))
    await core.db.dispose()


async def test_a_restart_mid_set_sends_the_sets_record_start_again_and_not_the_mode(db_url):
    clock = Clock()
    await _mid_set(db_url, clock)
    fake = FakeVision()
    fake.mode, fake.exercise = "active", "squat"  # vision kept counting while core restarted
    again, _, _ = await _core(db_url, clock, fake)
    try:
        view = again.view()
        assert view["state"] == "set" and view["sets"][0]["reps"] == 1
        await again.link.flush()
        await again.link.check()
        # re-sending `active` would reset vision's set mid-rep; the record_start may have been lost in the crash
        # (vision keeps the clip it is already recording)
        clip = f"{view['session']['id']}/{view['sets'][0]['id']}"
        assert fake.commands == [{"command": "record_start", "clip": clip, "t_from": T0 + 5.0}]
        clock.t = T0 + 15.05
        await again.vision_event(parse_event(rep(T0 + 15, count=2)))
        assert [(s["position"], s["reps"]) for s in again.view()["sets"]] == [(1, 2)]
    finally:
        await again.db.dispose()


async def test_a_restart_gives_a_restarted_vision_its_mode_back(db_url):
    clock = Clock()
    await _mid_set(db_url, clock)
    again, fake, _ = await _core(db_url, clock)  # vision restarted too: --mode off
    try:
        await again.link.flush()
        # the open set's record_start goes out at once (vision, still off, answers "cameras are off"); the mode
        # not before vision has said what it is in
        assert [c.get("command") for c in fake.commands] == ["record_start"]
        await again.link.check()
        assert fake.modes() == [("active", "squat")]
    finally:
        await again.db.dispose()


async def test_a_restart_while_resting_sends_the_last_sets_record_stop_again(db_url):
    clock = Clock()
    core, _, _ = await _core(db_url, clock)
    await core.start_session()
    await core.select_exercise("squat")
    clock.t = T0 + 12.05
    await core.vision_event(parse_event(rep(T0 + 12)))
    clock.t = T0 + 20.05
    await core.vision_event(parse_event(set_idle(T0 + 20, count=1)))
    view = core.view()
    clip = f"{view['session']['id']}/{view['sets'][0]['id']}"
    await core.db.dispose()  # core stopped before it sent the record_stop
    fake = FakeVision()
    fake.mode, fake.exercise = "active", "squat"
    again, _, _ = await _core(db_url, clock, fake)
    try:
        await again.link.flush()
        assert fake.commands == [{"command": "record_stop", "clip": clip, "t_to": T0 + 14.0, "discard": False}]
    finally:
        await again.db.dispose()


async def test_a_restart_after_the_timeout_ends_the_session_before_vision_is_told_anything(db_url):
    """core was down for longer than the session's timeout: start() ends the restored session (a timeout at its last
    activity) before it tells vision anything, so vision is never asked for `active`, nor to record the open set,
    for the second until the first tick would have ended it."""
    clock = Clock()
    await _mid_set(db_url, clock)  # the last activity: the rep at T0 + 12.05
    clock.t += 3 * 3600
    fake = FakeVision()  # vision is off
    again, _, _ = await _core(db_url, clock, fake)
    try:
        assert again.view()["state"] == "idle" and again.ended[0]["ended_reason"] == "timeout"
        assert again.ended[0]["ended_at"] == iso(T0 + 12)  # the rep's time, as Postgres has it
        await again.link.flush()
        await again.link.check()
        await again.link.flush()
        assert ("active", "squat") not in fake.modes() and fake.of("record_start") == []
        assert fake.mode == "off" and len(fake.of("record_stop")) == 1
    finally:
        await again.db.dispose()


async def test_ending_twice_answers_with_the_same_ended_session(db_url):
    clock = Clock()
    core, _, _ = await _core(db_url, clock)
    try:
        sid = (await core.start_session())[0]["session"]["id"]
        first = await core.end_session("dashboard")
        clock.t += 5
        again = await core.end_session("app")  # a double click, a retried request, or the phone ending it too
        assert first["state"] == again["state"] == "idle"
        assert first["ended_session"] == again["ended_session"]
        assert again["ended_session"]["id"] == sid and again["ended_session"]["ended_reason"] == "dashboard"
        clock.t += 601
        with pytest.raises(NoSession):
            await core.end_session("app")
    finally:
        await core.db.dispose()


async def test_ending_again_after_a_core_restart_answers_with_the_session_that_ended(db_url):
    clock = Clock()
    core, _, _ = await _core(db_url, clock)
    await core.start_session()
    clock.t += 30
    first = await core.end_session("dashboard")
    await core.db.dispose()
    clock.t += 5
    again, _, _ = await _core(db_url, clock)  # core restarted between the two (or the first answer was lost)
    try:
        assert (await again.end_session("app"))["ended_session"] == first["ended_session"]
        clock.t += 601
        with pytest.raises(NoSession):
            await again.end_session("app")
    finally:
        await again.db.dispose()


async def test_ending_again_after_a_core_restart_finds_a_session_that_timed_out(db_url):
    """A timed-out session's ended_at is its last activity, 20 minutes before the timeout ended it: the window for
    ending it again runs from when core ended it."""
    clock = Clock()
    core, _, _ = await _core(db_url, clock)
    sid = (await core.start_session())[0]["session"]["id"]
    clock.t += 1200.5
    await core.tick()  # the 20-minute timeout
    assert core.view()["state"] == "idle"
    await core.db.dispose()
    clock.t += 5
    again, _, _ = await _core(db_url, clock)  # core restarted, then the phone ends the workout it still shows
    try:
        ended = (await again.end_session("app"))["ended_session"]
        assert ended["id"] == sid and ended["ended_reason"] == "timeout" and ended["ended_at"] == iso(T0)
        clock.t += 601
        with pytest.raises(NoSession):
            await again.end_session("app")
    finally:
        await again.db.dispose()


async def test_a_session_that_timed_out_while_core_was_down_can_be_ended_again_after_another_restart(db_url):
    clock = Clock()
    core, _, _ = await _core(db_url, clock)
    sid = (await core.start_session())[0]["session"]["id"]
    await core.db.dispose()
    clock.t += 3 * 3600  # core was down for hours: the restored session times out at its first tick
    later, _, _ = await _core(db_url, clock)
    await later.tick()
    assert later.view()["state"] == "idle"
    await later.db.dispose()
    clock.t += 5
    again, _, _ = await _core(db_url, clock)
    try:
        assert (await again.end_session("app"))["ended_session"]["id"] == sid
    finally:
        await again.db.dispose()


async def _restored_after_hours(db_url, clock, *, exercise=None):
    """A session (squat chosen at T0 + 10 if exercise) restored by a core that was down for 3 hours, longer than the
    20-minute timeout: start() has ended it, before any tick. Returns (session id, the new core)."""
    core, _, _ = await _core(db_url, clock)
    sid = (await core.start_session())[0]["session"]["id"]
    if exercise:
        clock.t = T0 + 10
        await core.select_exercise(exercise)
    await core.db.dispose()
    clock.t += 3 * 3600
    again, _, _ = await _core(db_url, clock)
    assert again.workout.session_id is None  # restored, and ended as a timeout
    return sid, again


async def test_ending_a_session_restored_after_its_timeout_ends_it_as_a_timeout_at_its_last_activity(db_url):
    """core was down for hours and the phone ends the workout as soon as it is back: the session timed out (at its
    last activity), it was not ended by the app 3 hours later. Ending again answers with it, after a restart too."""
    clock = Clock()
    sid, again = await _restored_after_hours(db_url, clock)
    try:
        ended = (await again.end_session("app"))["ended_session"]
        assert ended["id"] == sid and ended["ended_reason"] == "timeout" and ended["ended_at"] == iso(T0)
        assert again.view()["state"] == "idle"
        assert (await again.end_session("app"))["ended_session"] == ended  # idempotent
    finally:
        await again.db.dispose()
    clock.t += 5
    third, _, _ = await _core(db_url, clock)  # and after another restart, from sessions.closed_at
    try:
        assert (await third.end_session("app"))["ended_session"] == ended
    finally:
        await third.db.dispose()


async def test_a_rep_for_a_session_restored_after_its_timeout_does_not_revive_it(db_url):
    clock = Clock()
    sid, again = await _restored_after_hours(db_url, clock, exercise="squat")
    try:
        await again.vision_event(parse_event(rep(clock.t - 0.05)))
        assert again.view()["state"] == "idle" and again.view()["sets"] == []
        ended = (await again.end_session("app"))["ended_session"]
        assert ended["id"] == sid and ended["ended_reason"] == "timeout" and ended["ended_at"] == iso(T0 + 10)
        async with again.db.sessions() as s:
            assert (await s.scalar(text("SELECT count(*) FROM sets"))) == 0
    finally:
        await again.db.dispose()


async def test_a_command_for_a_session_restored_after_its_timeout_finds_it_timed_out(db_url):
    clock = Clock()
    sid, again = await _restored_after_hours(db_url, clock, exercise="squat")
    try:
        with pytest.raises(NoSession):
            await again.set_weight(80, "dashboard")
        view, created = await again.start_session()  # a new workout, not the stale one
        assert created and view["session"]["id"] != sid
    finally:
        await again.db.dispose()


async def test_a_failed_save_rolls_the_workout_back(db_url, monkeypatch):
    core, fake, screen = await _core(db_url)
    try:
        await core.start_session()

        async def broken(*args, **kwargs):
            raise RuntimeError("a bug")  # not an outage: a 500, but rolled back all the same

        monkeypatch.setattr(store, "apply", broken)
        with pytest.raises(DatabaseFailed):
            await core.select_exercise("squat")
        monkeypatch.undo()
        assert core.view()["state"] == "watching" and screen.states[-1]["state"] == "watching"
        await core.link.flush()
        assert fake.modes() == [("watching", None)]  # vision never heard of the squat
    finally:
        await core.db.dispose()


async def test_seen_acks_feed_the_latency_stats(db_url):
    core, _, _ = await _core(db_url)
    try:
        core.seen(T0 - 0.08)
        assert core.latency.summary()["p50_ms"] == pytest.approx(80.0, abs=0.1)
    finally:
        await core.db.dispose()


async def test_a_heart_rate_reading_is_broadcast_and_never_touches_postgres(db_url, monkeypatch):
    clock = Clock()
    core, fake, screen = await _core(db_url, clock)
    try:
        await core.start_session()

        async def no_database(*args, **kwargs):
            raise AssertionError("a heart-rate reading touched Postgres")

        for name in ("apply", "load_open", "load_last_session", "load_recent_sessions", "probe_write"):
            monkeypatch.setattr(store, name, no_database)
        clock.t = T0 + 5
        await core.heart_rate(120, T0 + 4.5)
        assert screen.states[-1]["heart_rate"] == {"bpm": 120, "at": iso(T0 + 4.5)}
        clock.t = T0 + 1300  # past the 20-minute timeout: a reading doesn't end the session (the ticker does)
        await core.heart_rate(121, T0 + 1299)
        assert screen.states[-1]["state"] == "watching" and screen.states[-1]["heart_rate"]["bpm"] == 121
    finally:
        monkeypatch.undo()
        await core.db.dispose()
