"""The core service (M3 plan Decisions 1, 6, 12): everything that changes the workout runs under one asyncio lock:
the Workout produces effects, the database effects are saved in one transaction, vision commands are queued in order,
and the new state is pushed to every WebSocket client.

The in-memory workout never runs ahead of what is stored: each step runs on a copy, which replaces the workout only
once its effects are saved. When a save fails the workout is reloaded from Postgres (the commit may have gone through
with only its answer lost); if that fails too core is `dirty` and answers every command and workout event NotApplied
(503) without touching the workout, until a reload succeeds. The state shows why: `db_ok` false and `db_problem`
"offline" (the reload failed with Unavailable) or "refused" (DatabaseFailed). While dirty, a reload is tried at most
once every RECOVER_EVERY_S (by the ticker, or whatever comes first): a frozen Postgres can take seconds to fail one,
under the lock, and in between everything is answered the same at once. When the save failed with an outage but the
reload worked (the disk under Postgres is full: every INSERT fails, every SELECT works), core is not dirty, but the
answer is a 503 all the same. When the step is one that is tried again by itself (a vision event: vision resends a
503; a tick; the end of a timed-out session), the state says "offline" (save_failed) too, until a save works or, as
nothing may try again (vision restarted and lost its queue), a test write by the ticker does (store.probe_write, at
most once every RECOVER_EVERY_S). A dashboard command's 503 says "offline" to whoever pressed it, and is not repeated:
it leaves the state alone.

What an answer means decides what vision does with an event. A 500 (DatabaseFailed, with its reason) means Postgres
refused this command's or event's own change (a constraint, bad data, a bug) and core's state matches Postgres (it
was reloaded): vision retries it a few times, then drops it (never a mode event). Anything else that blocks it is a
503 (Unavailable): nothing was tried, or core's state is not known, so retry later; vision resends it for as long as
that lasts, so nothing it counted is lost. A plain Unavailable is an outage (database_offline: Postgres could not be
reached or did not answer in time); NotApplied is core unable to try at all: it is dirty, or Postgres refuses the
save that ends a timed-out session, which must come first (end_refused; the state says "refused" then too). The
503's body carries the same db_problem, for the dashboard's "Database offline — nothing changed" or "Database not
saving — nothing changed"."""

from __future__ import annotations

import asyncio
import json
import logging
import shutil
import time
import uuid
from collections.abc import Awaitable, Callable
from pathlib import Path

from sqlalchemy import exc as sa_exc

from gymcore import coaching_store, edits, history, store
from gymcore.config import Timing
from gymcore.db import Database
from gymcore.effects import DB_EFFECTS, SessionClosed, VisionCommand, VisionMode
from gymcore.exercises import ExerciseInfo
from gymcore.hub import Hub
from gymcore.latency import LatencyStats
from gymcore.timeutil import iso
from gymcore.vision_events import CameraEvent, IgnoredEvent, RepEvent
from gymcore.vision_link import VisionLink
from gymcore.workout import Conflict, UnknownExercise, Workout

log = logging.getLogger(__name__)
RECENT_END_S = 600.0  # "end" again this soon after a session ended answers with that session (Decision 5)
RECOVER_EVERY_S = 5.0  # while dirty, Postgres is tried again at most this often
# SQLSTATE classes of an outage rather than a refusal: 08 connection exception, 53 insufficient resources (too many
# connections, disk full), 57 operator intervention (statement_timeout's query_canceled, shutdown, starting up), 58
# system error (58030 an I/O error: the disk under Postgres failed). Class 58 also holds lasting errors such as 58P01
# (undefined_file: a file Postgres needs is gone): those are 503s too, retried until someone fixes Postgres
OFFLINE_SQLSTATE_CLASSES = ("08", "53", "57", "58")


class Unavailable(Exception):
    """Nothing was changed and the event should be sent again later (503; vision retries a 503 for as long as it
    lasts). Raised as is for an outage: Postgres is unreachable or did not answer in time."""


class NotApplied(Unavailable):
    """Core could not even try this command or event (503): it is dirty, or something it must do first failed. Its
    state is not known to match Postgres, so "retry later" is the honest answer, whether the database is offline or
    refused; vision retries a 503 for as long as it lasts. The cause stays in the message, and `problem` is the
    state's db_problem ("offline" or "refused"), which the 503's body carries too (the dashboard's message)."""

    def __init__(self, message: str, problem: str) -> None:
        super().__init__(message)
        self.problem = problem


class DatabaseFailed(Exception):
    """Postgres is up but refused this command's or event's own change or read (a constraint, bad data, a bug):
    nothing was changed and core's state matches Postgres (500; vision retries an event answered 500 a few times,
    then drops it with an error, except a mode event)."""


def database_offline(exc: BaseException) -> bool:
    """Whether a database error means Postgres could not be reached or did not answer in time (an outage, 503), not
    that it refused the work (500). Outages: OSError (asyncpg raises ConnectionRefusedError when connecting to a
    stopped Postgres, and TimeoutError for the connect and command timeouts), SQLAlchemy's pool TimeoutError,
    OperationalError and InterfaceError, any DBAPIError whose connection was invalidated (closed mid-statement), and
    one whose SQLSTATE is in OFFLINE_SQLSTATE_CLASSES (asyncpg's errors mostly come as a plain DBAPIError)."""
    if isinstance(exc, OSError | sa_exc.TimeoutError | sa_exc.OperationalError | sa_exc.InterfaceError):
        return True
    if isinstance(exc, sa_exc.DBAPIError) and exc.connection_invalidated:
        return True
    state = getattr(exc, "sqlstate", None) or getattr(getattr(exc, "orig", None), "sqlstate", None)
    return isinstance(state, str) and state[:2] in OFFLINE_SQLSTATE_CLASSES


def db_failure(exc: BaseException, what: str) -> Exception:
    """The answer for a failed database call: Unavailable for an outage, else DatabaseFailed naming the error (its
    full text, with the SQL, goes to the log only)."""
    if database_offline(exc):
        return Unavailable(f"{what}; the database is unavailable")
    orig = getattr(exc, "orig", None)
    kind = type(exc).__name__ + (f" ({type(orig).__name__})" if orig is not None else "")
    return DatabaseFailed(f"{what}; the database refused it: {kind}")


def _failure_text(exc: BaseException) -> str:
    return f"{type(exc).__name__}: {exc}"


class Core:
    def __init__(
        self,
        db: Database,
        link: VisionLink,
        hub: Hub,
        catalogue: dict[str, ExerciseInfo],
        timing: Timing = Timing(),
        clock: Callable[[], float] = time.time,
        version: str = "dev",
        new_id: Callable[[], uuid.UUID] = uuid.uuid4,
        recordings_dir: Path | None = None,
    ) -> None:
        self.db, self.link, self.hub, self.catalogue = db, link, hub, catalogue
        self.recordings_dir = recordings_dir  # vision's set clips: a deleted set's folder goes (None: kept)
        self.timing, self.clock, self.version, self._new_id = timing, clock, version, new_id
        self.workout = Workout(catalogue, timing, new_id)
        self.lock = asyncio.Lock()
        self.latency = LatencyStats()
        self.ended: tuple[dict, float] | None = None  # the last session that ended, and when (core's clock)
        self.dirty = False  # a save and the reload after it failed: Postgres may hold more than self.workout
        self.reload_tried: float | None = None  # when the last failed reload was tried (core's clock)
        # why: Unavailable or DatabaseFailed (never NotApplied, which only answers with its text)
        self.reload_failed: Exception = Unavailable("nothing was changed; the database is unavailable")
        self.reload_logged: str | None = None  # the last reload failure logged (_failure_text), while dirty
        self.end_refused: DatabaseFailed | None = None  # Postgres refused the save that ends a timed-out session
        self.end_failed: Exception | None = None  # the last try to end it failed (with this answer), and when
        self.end_tried: float | None = None
        self.end_logged: str | None = None  # the last failure of that save logged (_failure_text)
        # the last save of a step tried again by itself failed with an outage (and the reload after it worked: core is
        # not dirty), until a save or a test write works; and when the last of those failed (core's clock)
        self.save_failed: Unavailable | None = None
        self.write_tried: float | None = None
        self.probe_logged: str | None = None  # the last failure of a test write logged (_failure_text)
        link.on_change = self.broadcast

    async def start(self) -> None:
        """Sync the exercise catalogue, restore an open workout, tell vision what to do. A session whose timeout is
        already due (core was down longer than that) is ended first, as the first tick would: vision is not asked
        for `active` (nor the open set's record_start) only to be switched off a second later."""
        await store.sync_exercises(self.db, self.catalogue)
        async with self.lock:
            resend = await self._reload()  # what a crash may have kept from vision (Workout.restore)
            if self.workout.timed_out(self.clock()):
                try:  # ending it says "off" to vision (and stops the open set's clip): resend is moot
                    await self._end_timed_out()
                except Unavailable as exc:  # logged where the save failed; the ticker tries again
                    log.warning("the session that timed out while core was down is not ended yet: %s", exc)
                return
            self._after_reload(resend)

    # state ------------------------------------------------------------------------------------------------------

    def view(self) -> dict:
        return {**self.workout.view(self.clock()), "vision": self.link.status(), "version": self.version,
                "db_ok": self.db_problem() is None, "db_problem": self.db_problem()}  # fmt: skip

    def db_problem(self) -> str | None:
        """Why core can't save: while it is dirty, "offline" (Postgres can't be reached: Unavailable) or "refused"
        (it is up but refused the reload: DatabaseFailed). Otherwise "offline" while the last save failed with an
        outage although the reload after it worked (save_failed: e.g. the disk is full, so every INSERT fails and
        every SELECT works; only for a step that is tried again by itself, and until a save or a test write works),
        and "refused" while Postgres refuses the save that ends a timed-out session (end_refused: nothing else can be
        saved before it); the last failure wins. None otherwise."""
        if self.dirty:
            return "offline" if isinstance(self.reload_failed, Unavailable) else "refused"
        if self.save_failed is not None:
            return "offline"
        return "refused" if self.end_refused is not None else None

    def state_text(self) -> str:
        return json.dumps({"type": "state", "state": self.view()})

    def broadcast(self) -> None:
        if self.hub.clients:
            self.hub.push_state(self.state_text())

    def preview_active(self) -> bool:
        return self.workout.session_id is not None and self.link.connected

    def seen(self, t: float) -> None:
        self.latency.add((self.clock() - t) * 1000.0)

    def _want_vision(self) -> None:
        w = self.workout
        if w.session_id is None:
            self.link.want("off", None)
        elif w.block is None or not w.block.exercise.counted:  # a manual exercise: the cameras run, nothing is counted
            self.link.want("watching", None)
        else:
            self.link.want("active", w.block.exercise.slug)

    async def _reload(self) -> list:
        """Replace the in-memory workout with what Postgres has. Keeps the unsaved bits (pending weight, notice, the
        heart-rate readings) when it is the same session. Vision's set number and counts come from Postgres: after a
        failed save they are the last saved rep's (or none, if vision's mode event since reset them: SetVisionReset),
        so the rep vision resends (core answered 5xx) is taken. Returns Workout.restore's vision commands."""
        old = self.workout
        new = Workout(self.catalogue, self.timing, self._new_id)
        restored = await store.load_open(self.db, self.catalogue)
        resend: list = []
        if restored is not None:
            resend = new.restore(restored, self.clock())
            if restored.session_id == old.session_id:
                new.pending, new.notice, new.last_rep_t = old.pending, old.notice, old.last_rep_t
                # the heart-rate readings are in memory only (Postgres has none): without them a reload (a failed
                # save, every edit) would leave the open set and the view without heart rate
                new.heart_rates, new.hr_latest, new.hr_from = old.heart_rates, old.hr_latest, old.hr_from
        self.workout = new
        return resend

    async def _recover(self) -> None:
        """While dirty, reload the workout from Postgres first; NotApplied (503) if it still can't be read, or if the
        last try was less than RECOVER_EVERY_S ago (then the database is not touched; a clock that went back allows a
        try). Whatever the reload's failure, the command or event itself was not tried, so it is never a 500 (which
        vision would drop); reload_failed keeps the failure classified, for db_problem. The caller holds the lock."""
        if not self.dirty:
            return
        now = self.clock()
        if self.reload_tried is not None and 0 <= now - self.reload_tried < RECOVER_EVERY_S:
            raise NotApplied(str(self.reload_failed), self.db_problem())
        try:
            resend = await self._reload()
        except Exception as exc:
            self.reload_tried = self.clock()
            self.reload_failed = db_failure(exc, "nothing was changed")
            if _failure_text(exc) != self.reload_logged:  # a new failure; the same one again is not logged every try
                self.reload_logged = _failure_text(exc)
                log.warning("reloading the workout failed again, now with %s", self.reload_logged, exc_info=exc)
            raise NotApplied(str(self.reload_failed), self.db_problem()) from exc
        self.dirty, self.reload_logged = False, None
        log.warning("Postgres is back: the workout is reloaded from it")
        if not self.workout.timed_out(self.clock()):  # else _ready ends it next: record_stop, then "off" (or, if
            self._after_reload(resend)  # that fails, _apply switches vision off): it is never told to resume it
        self.broadcast()

    def _after_reload(self, resend: list) -> None:
        """Tell vision what the reloaded workout wants, and resend what a lost answer may have kept from it (e.g. the
        open set's record_start, should a commit have gone through unanswered; VisionLink.resend does not queue one
        that is still waiting). A session already past its timeout ends at the next try (its save failed now, or
        Postgres was down for longer than the timeout): vision is switched off, not told to resume it."""
        if self.workout.timed_out(self.clock()):
            self.link.want("off", None)
            return
        self._want_vision()
        for e in resend:
            self.link.resend(e.command)

    async def _ready(self) -> None:
        """Bring the workout up to date before a command or a vision event reads or changes it: reload it while dirty
        (_recover), then end a session whose timeout is already due (Workout.tick, as the ticker would). A session
        restored after core or Postgres was down for longer than the timeout has not had a tick yet: without this an
        "end" would close it as ended by the app hours after its last activity, and a rep or a command would revive
        it. The caller holds the lock."""
        await self._recover()
        await self._end_timed_out()

    async def _end_timed_out(self) -> None:
        """End the session if its timeout is already due (Workout.tick). When Postgres refuses that save (and the
        reload after it works: core is not dirty) nothing else may be tried before it, so the answer is NotApplied
        (503: vision keeps what it sends), and end_refused makes the state say "refused" until the session ends.

        After a failed try the end is tried again at most once every RECOVER_EVERY_S, as a reload while dirty (a
        clock that went back allows a try): in between the answer is NotApplied at once, and Postgres, the clients
        and vision are left alone. A failure of the save is logged with its traceback only when it is new."""
        now = self.clock()
        if self.workout.timed_out(now):
            if self.end_tried is not None and 0 <= now - self.end_tried < RECOVER_EVERY_S:
                raise NotApplied(f"could not end the timed-out session first: {self.end_failed}", self.db_problem())
            try:
                await self._apply(lambda w, now: w.tick(now), retried=True, ending=True)
            except (DatabaseFailed, Unavailable) as exc:
                self.end_failed, self.end_tried = exc, self.clock()
                if not isinstance(exc, DatabaseFailed):
                    raise
                first, self.end_refused = self.end_refused is None, exc
                if first:  # _apply broadcast the state before end_refused was set
                    self.broadcast()
                raise NotApplied(f"could not end the timed-out session first: {exc}", self.db_problem()) from exc
        self.end_failed = self.end_tried = self.end_logged = None
        if self.end_refused is not None:
            self.end_refused = None
            self.broadcast()

    async def _run(self, step: Callable[[Workout, float], list], fast: bool = False, quiet: bool = False,
                   retried: bool = False) -> list:  # fmt: skip
        """_ready, then apply one workout step (_apply). The caller holds the lock."""
        await self._ready()
        return await self._apply(step, fast, quiet, retried)

    async def _apply(self, step: Callable[[Workout, float], list], fast: bool = False, quiet: bool = False,
                     retried: bool = False, ending: bool = False) -> list:  # fmt: skip
        """Apply one workout step: step(workout, now) runs on a copy of the workout, which replaces it once the step's
        database effects are saved. The caller holds the lock. quiet: broadcast only if something happened. retried:
        the step is tried again by itself (a vision event, a tick, the end of a timed-out session), so a save failing
        with an outage sets save_failed; a dashboard command's failure is its own 503 and leaves it alone. ending: the
        end of a timed-out session (_end_timed_out), whose failed save is logged only when its failure is new."""
        started = self.workout.started_t
        work = self.workout.copy()
        effects = step(work, self.clock())
        saved = [e for e in effects if isinstance(e, DB_EFFECTS)]
        if saved:
            try:
                await store.apply(self.db, saved, fast=fast)
            except Exception as exc:
                if not ending or _failure_text(exc) != self.end_logged:
                    log.exception("saving %d effects failed; reloading the workout from Postgres", len(saved))
                if ending:
                    self.end_logged = _failure_text(exc)
                what = "could not save the change, nothing was changed"
                answer = db_failure(exc, what)
                try:
                    self._after_reload(await self._reload())
                    # an outage the reload did not share is still a lasting block for what is tried again by itself
                    # (vision resends 503s): the state says so until a save or a test write works. A refusal is this
                    # change's own 500: core can save the next one
                    if retried:
                        self.save_failed = answer if isinstance(answer, Unavailable) else None
                        self.write_tried = self.clock()
                except Exception as reload_exc:  # core can't go on: a 503 whatever the reload's failure (_recover)
                    log.error("reloading the workout failed too: core answers 503 until a reload works",
                              exc_info=reload_exc)  # fmt: skip
                    self.reload_logged = _failure_text(reload_exc)
                    self.dirty, self.reload_tried, self.save_failed = True, self.clock(), None  # dirty says it
                    self.reload_failed = db_failure(reload_exc, what)
                    answer = NotApplied(str(self.reload_failed), self.db_problem())
                self.broadcast()
                raise answer from exc
            self.save_failed = self.write_tried = self.probe_logged = None
        self.workout = work
        for e in effects:
            if isinstance(e, SessionClosed):
                summary = {"id": str(e.session_id), "started_at": iso(started), "ended_at": iso(e.t),
                           "ended_reason": e.reason}  # fmt: skip
                self.ended = (summary, self.clock())
            if isinstance(e, VisionMode):
                self.link.set_mode(e.mode, e.exercise)
            elif isinstance(e, VisionCommand):
                self.link.send(e.command)
        if effects or not quiet:
            self.broadcast()
        return effects

    # commands ---------------------------------------------------------------------------------------------------

    async def start_session(self) -> tuple[dict, bool]:
        async with self.lock:
            await self._ready()
            created = self.workout.session_id is None
            await self._run(lambda w, now: w.start(now))
            return self.view(), created

    async def select_exercise(self, slug: str) -> dict:
        async with self.lock:
            await self._ready()
            w = self.workout
            last = coaching = None
            earlier: tuple = ()
            changing = w.block is None or w.block.exercise.slug != slug
            if w.session_id is not None and slug in self.catalogue and changing:
                try:
                    recent = await store.load_recent_sessions(self.db, slug, exclude=w.session_id)
                    last, earlier = (recent[0] if recent else None), recent[1:]
                    coaching = await coaching_store.load_coaching(self.db, slug)
                except Exception as exc:
                    raise db_failure(exc, "could not read the exercise's last session and coaching") from exc
            await self._run(lambda w, now: w.select_exercise(slug, now, last, coaching, earlier))
            return self.view()

    async def set_weight(self, kg: float, source: str) -> dict:
        async with self.lock:
            await self._run(lambda w, now: w.set_weight(kg, source, now))
            return self.view()

    async def end_set(self) -> dict:
        async with self.lock:
            await self._run(lambda w, now: w.end_set(now))
            return self.view()

    async def start_set(self) -> dict:
        """Start set, for a manual exercise (Workout.start_set)."""
        async with self.lock:
            await self._run(lambda w, now: w.start_set(now))
            return self.view()

    async def heart_rate(self, bpm: int, t: float) -> None:
        """A reading from the Watch (Workout.heart_rate), shown to every client. Never touches Postgres: the step has
        no database effects, so _apply saves nothing, and it runs without _ready, which could reload a dirty workout
        or end a timed-out session (the ticker and the next command do those). NoSession (409) with no workout."""
        async with self.lock:
            await self._apply(lambda w, now: w.heart_rate(bpm, t, now))

    async def edit(self, change: Callable[[edits.Live], Awaitable[edits.Edited]]) -> dict:
        """A correction (edits.py) under the lock, so it never races a rep event. When it is to the workout in
        progress, the workout is reloaded from Postgres (as after a restart; `ending` kept: reps vision counted in a
        set core just ended still don't open a new one) and the new state goes to every client. Returns the edited
        session's detail (GET /sessions/{id})."""
        async with self.lock:
            await self._ready()
            w = self.workout
            s = w.open_set
            live = edits.Live(w.session_id, s.id if s else None, w.block.id if s else None,
                              w.block.exercise.slug if s else None)  # fmt: skip
            try:
                done = await change(live)
            except (edits.NotFound, Conflict, ValueError, UnknownExercise):
                raise
            except Exception as exc:
                raise db_failure(exc, "the change was not saved") from exc
            self._delete_clips(done.clips)
            if done.session_id == w.session_id:
                ending = w.ending
                try:
                    resend = await self._reload()
                except Exception as exc:  # saved, but core no longer knows its workout: a 503 until a reload works
                    log.exception("reloading the workout after an edit failed")
                    self.dirty, self.reload_tried = True, self.clock()
                    self.reload_failed = db_failure(exc, "the change was saved; reloading the workout failed")
                    self.reload_logged = _failure_text(exc)
                    self.broadcast()
                    raise NotApplied(str(self.reload_failed), self.db_problem()) from exc
                self.workout.ending = ending
                self._after_reload(resend)
                self.broadcast()
            try:
                return await history.session_detail(self.db, done.session_id)
            except Exception as exc:
                raise db_failure(exc, "the change was saved but could not be read back") from exc

    def _delete_clips(self, clips: tuple[str, ...]) -> None:
        """A deleted set's clip folders (vision's --clips directory, mounted for core as GYM_RECORDINGS_DIR). One
        already gone is fine; one that can't be deleted is logged and kept."""
        for clip in clips:
            if self.recordings_dir is None:
                log.warning("set clips %s kept: GYM_RECORDINGS_DIR is not set", clip)
                continue
            path = self.recordings_dir / clip
            try:
                shutil.rmtree(path)
            except FileNotFoundError:
                pass
            except OSError:
                log.exception("could not delete the set's clips %s", path)

    async def end_session(self, reason: str) -> dict:
        """End the workout: the idle state plus `ended_session`. Idempotent: with no workout open, a session that
        was ended in the last RECENT_END_S is answered again (NoSession, 409, otherwise); after a core restart, one
        that Postgres says was ended then (its closed_at: a timed-out session's ended_at is at least 20 minutes
        earlier)."""
        async with self.lock:
            await self._ready()
            if self.workout.session_id is None:
                if self.ended is not None and self.clock() - self.ended[1] <= RECENT_END_S:
                    return {**self.view(), "ended_session": self.ended[0]}
                try:
                    summary = await store.load_recently_ended(self.db, self.clock() - RECENT_END_S)
                except Exception as exc:
                    raise db_failure(exc, "could not read the last session") from exc
                if summary is not None:
                    return {**self.view(), "ended_session": summary}
            await self._run(lambda w, now: w.end(now, reason))  # NoSession with no workout open
            return {**self.view(), "ended_session": self.ended[0]}

    async def tick(self) -> None:
        async with self.lock:
            await self._run(lambda w, now: w.tick(now), quiet=True, retried=True)
            await self._probe_writes()

    async def _probe_writes(self) -> None:
        """While save_failed is set, try a test write (store.probe_write) at most once every RECOVER_EVERY_S after
        the last failed save or test write (a clock that went back allows a try), and clear it once one works: the
        step that failed may never be tried again (vision restarted and lost its queue). A failure is logged only
        when it is new. The caller holds the lock."""
        if self.save_failed is None:
            return
        now = self.clock()
        if self.write_tried is not None and 0 <= now - self.write_tried < RECOVER_EVERY_S:
            return
        try:
            await store.probe_write(self.db)
        except Exception as exc:
            self.write_tried = self.clock()
            if _failure_text(exc) != self.probe_logged:
                self.probe_logged = _failure_text(exc)
                log.warning("a test write failed: the state says the database is offline (%s)", self.probe_logged)
            return
        self.save_failed = self.write_tried = self.probe_logged = None
        log.warning("a test write worked: Postgres takes saves again")
        self.broadcast()

    async def vision_event(self, event) -> None:
        if isinstance(event, IgnoredEvent):
            return
        if isinstance(event, CameraEvent):
            self.link.note_camera(event.camera, event.status, event.message or "")
            return
        async with self.lock:  # a mode event goes to the workout too: vision's set numbers start again
            await self._run(lambda w, now: w.on_vision(event, now), fast=isinstance(event, RepEvent), quiet=True,
                            retried=True)  # fmt: skip


async def run_ticker(core: Core, every: float = 1.0) -> None:
    """The set backstop and the session timeout (Workout.tick) about once a second. A database failure is not logged
    here: Core._run logs a failed save where it happens, and while core is dirty each tick only repeats the answer."""
    while True:
        await asyncio.sleep(every)
        try:
            await core.tick()  # while core is dirty this is what notices Postgres is back
        except (Unavailable, DatabaseFailed):
            pass
        except Exception:
            log.exception("tick failed")
