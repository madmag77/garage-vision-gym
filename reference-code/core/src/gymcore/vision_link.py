"""Core -> vision commands, in order (M3 plan Decision 6).

One FIFO holds mode changes and one-shot commands (reset_set, record_start, record_stop), so a set's record_stop always
reaches vision before the `off` that follows it. While vision is unreachable the head waits and run() retries with
backoff; a command vision rejects (4xx) is logged and dropped. What core resends after a reload (resend) is not queued
again while an identical one waits, so a save that keeps failing cannot grow the queue. check() reads GET /health.
Core's belief about vision's mode starts unknown and is seeded by the first answer: want() (core's startup) sends
nothing before that, and afterwards only a mode vision is not in, so a core restart never resets vision's set by
re-sending its mode. After that, when vision's mode differs from the wanted one on two checks in a row (vision
restarted) the mode is sent again; one mismatch may just be a command vision has not applied yet. /health's
`events.auth_failing` (vision's events refused with 401/403) becomes the status's `warning`, and so do a growing
`events.refused` (events vision dropped after core answered 500 several times) and `events.dropped` (the oldest events
dropped from vision's full queue), each for REFUSED_WARNING_S after the last one, and `events.head_blocked_s` past
HEAD_BLOCKED_WARNING_S (every event waits behind one core does not take: a mode event core refuses, which vision never
drops, or any event while core answers 503 or not at all)."""

from __future__ import annotations

import asyncio
import logging
import time
from collections import deque
from collections.abc import Callable

from gymcore.vision import VisionRejected, VisionUnavailable

log = logging.getLogger(__name__)
AUTH_WARNING = (
    "Core refuses vision's events (wrong token): reps are not being counted. "
    "Give core and vision the same GYM_API_TOKEN and restart them."
)

REFUSED_WARNING_S = 600.0  # the warning about events vision dropped is shown this long after the last one
HEAD_BLOCKED_WARNING_S = 30.0  # vision's events stuck behind one core does not take this long are a warning


def refused_warning(n: int) -> str:
    return f"Vision dropped {n} event{'' if n == 1 else 's'} core refused: reps may be missing."


def dropped_warning(n: int) -> str:
    return f"Vision's event queue was full: it dropped {n} event{'' if n == 1 else 's'}, reps may be missing."


def head_warning(events: dict) -> str | None:
    """The warning for vision's events stuck behind one core does not take (its /health's events.head_blocked_s,
    head_type, head_status): a mode event core refuses (500) is never dropped, and no event is while core answers
    503 or not at all. Not while vision's token is refused: AUTH_WARNING says why then."""
    blocked = events.get("head_blocked_s")
    if not _number(blocked) or blocked < HEAD_BLOCKED_WARNING_S or events.get("auth_failing"):
        return None
    status, kind = events.get("head_status"), events.get("head_type") or "unknown"
    if status == 500:
        how = "core refuses"
    else:
        how = f"core has not taken ({f'HTTP {status}' if _number(status) else 'no answer'})"
    return f"Vision's events are stuck behind a {kind} event {how}: reps are not arriving."


def _number(value) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


class _Drops:
    """Events vision dropped lately, from one of its /health's event counters (events.refused, events.dropped): the
    first count core sees is not news. A restarted vision counts from 0 again, so all its count is new: it restarted
    when its boot_id changed, or (a vision without one) when the count is smaller. The count is kept until
    REFUSED_WARNING_S after the last drop."""

    def __init__(self) -> None:
        self.seen: int | None = None  # the counter at the last health check
        self.n, self.at = 0, 0.0  # events dropped lately, and when the last was seen

    def update(self, count, now: float, restarted: bool = False) -> int:
        """The new count (restarted: from a new vision process); returns how many were dropped since the last
        check."""
        if now - self.at >= REFUSED_WARNING_S:
            self.n = 0
        new = 0
        if isinstance(count, int) and not isinstance(count, bool):
            if self.seen is not None:
                new = max(0, count if restarted or count < self.seen else count - self.seen)
                if new:
                    self.n, self.at = self.n + new, now
            self.seen = count
        return new


def mode_command(mode: str, exercise: str | None) -> dict:
    return {"mode": mode, "exercise": exercise} if mode == "active" else {"mode": mode}


class VisionLink:
    def __init__(
        self,
        client,
        on_change: Callable[[], None] | None = None,
        health_every: float = 2.0,
        backoff: tuple[float, float] = (0.5, 5.0),
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.client, self.on_change, self.clock = client, on_change, clock
        self.health_every, self.backoff = health_every, backoff
        self.desired: tuple[str, str | None] | None = None  # what core wants; None until it says
        self.seeded = False  # vision's mode is known: a health check answered or a mode command went through
        self.connected = False
        self.mode: str | None = None  # vision's mode as last seen or set
        self.exercise: str | None = None
        self.cameras: dict[str, dict] = {}
        self.warning: str | None = None
        self._fifo: deque[dict] = deque()
        self._wake = asyncio.Event()
        self._sending = asyncio.Lock()
        self._mismatches = 0
        self._refused = _Drops()  # events vision dropped after core refused them (events.refused)
        self._dropped = _Drops()  # events vision dropped from its full queue (events.dropped)
        self._boot_id: str | None = None  # the vision process that answered the last health check

    # queueing (called with core's lock held) --------------------------------------------------------------------

    def set_mode(self, mode: str, exercise: str | None) -> None:
        self.desired = (mode, exercise if mode == "active" else None)
        self._fifo.append(mode_command(*self.desired))
        self._wake.set()

    def want(self, mode: str, exercise: str | None) -> None:
        """The mode core wants (at startup, after a reload). Sent only when vision is known to be in another one;
        before the first health check nothing is sent, and check() sends it then if vision needs it."""
        target = (mode, exercise if mode == "active" else None)
        if target == self.desired:
            return
        self.desired = target
        modes_queued = any("mode" in c for c in self._fifo)
        if self.seeded and (modes_queued or target != (self.mode, self.exercise)):
            self._fifo.append(mode_command(*target))
            self._wake.set()

    def send(self, command: dict) -> None:
        self._fifo.append(dict(command))
        self._wake.set()

    def resend(self, command: dict) -> None:
        """A command that may have been lost (core reloaded its workout: a record_start or record_stop, which vision
        takes twice as once). Not queued again while an identical one is still queued: a save that keeps failing
        resends it every time, and while vision is unreachable the queue must not grow without bound."""
        if command not in self._fifo:
            self.send(command)

    # status -----------------------------------------------------------------------------------------------------

    def status(self) -> dict:
        """What clients show. While vision is unreachable its mode is unknown: null (core keeps its last view of it,
        for want()). Its cameras and warning are cleared when it is lost (_lost); camera events can come again."""
        mode, exercise = (self.mode, self.exercise) if self.connected else (None, None)
        return {"connected": self.connected, "mode": mode, "exercise": exercise,
                "cameras": {k: dict(v) for k, v in self.cameras.items()}, "warning": self.warning}  # fmt: skip

    def _update(self, **changes) -> None:
        if any(getattr(self, k) != v for k, v in changes.items()):
            for k, v in changes.items():
                setattr(self, k, v)
            if self.on_change is not None:
                self.on_change()

    def _lost(self) -> None:
        self._update(connected=False, cameras={}, warning=None)

    def note_camera(self, camera: str, status: str, message: str = "") -> None:
        if self.cameras.get(camera) != {"status": status, "message": message}:
            self._update(cameras={**self.cameras, camera: {"status": status, "message": message}})

    # sending ----------------------------------------------------------------------------------------------------

    async def flush(self) -> bool:
        """Send queued commands in order. False when vision is unreachable (the rest stay queued)."""
        async with self._sending:
            while self._fifo:
                command = self._fifo[0]
                try:
                    await self.client.control(command)
                except VisionUnavailable as exc:
                    log.debug("vision unreachable: %s", exc)
                    self._lost()
                    return False
                except VisionRejected as exc:
                    log.warning("vision rejected a command: %s", exc)
                else:
                    if "mode" in command:
                        self.seeded = True
                        self._update(connected=True, mode=command["mode"], exercise=command.get("exercise"))
                    else:
                        self._update(connected=True)
                self._fifo.popleft()
            return True

    async def check(self) -> None:
        try:
            health = await self.client.health()
        except VisionUnavailable:
            self._lost()
            return
        cameras = {name: {"status": str(h.get("status")), "message": str(h.get("message") or "")}
                   for name, h in (health.get("cameras") or {}).items()}  # fmt: skip
        mode = health.get("mode")
        exercise = health.get("exercise") if mode == "active" else None
        events = health.get("events") or {}
        auth = AUTH_WARNING if events.get("auth_failing") else None
        if auth and auth not in (self.warning or ""):
            log.error("vision's events are refused with 401/403: core and vision have different GYM_API_TOKENs")
        boot_id = health.get("boot_id")
        restarted = self._boot_id is not None and boot_id != self._boot_id
        self._boot_id = boot_id if isinstance(boot_id, str) else None
        drops = self._drop_warnings(events, restarted)
        warning = " ".join(w for w in (auth, *drops, head_warning(events)) if w) or None
        self._update(connected=True, mode=mode, exercise=exercise, cameras=cameras, warning=warning)
        first, self.seeded = not self.seeded, True
        if self.desired is None or self._fifo or (mode, exercise) == self.desired:
            self._mismatches = 0
            return
        self._mismatches += 1
        if first or self._mismatches >= 2:  # nothing was in flight before the first check: no need to wait
            self._mismatches = 0
            log.warning("vision is in %s/%s, core wants %s/%s: sending the mode", mode, exercise, *self.desired)
            self._fifo.append(mode_command(*self.desired))
            await self.flush()

    def _drop_warnings(self, events: dict, restarted: bool) -> list[str | None]:
        """The warnings for events vision dropped lately: after core refused them (events.refused), and from its
        full queue (events.dropped). restarted: vision's boot_id changed, its counts are all new."""
        now = self.clock()
        if new := self._refused.update(events.get("refused"), now, restarted):
            log.warning("vision dropped %d event(s) core refused (with a 500, several times)", new)
        if new := self._dropped.update(events.get("dropped"), now, restarted):
            log.warning("vision dropped %d event(s) from its full queue", new)
        return [refused_warning(self._refused.n) if self._refused.n else None,
                dropped_warning(self._dropped.n) if self._dropped.n else None]  # fmt: skip

    async def run(self) -> None:
        loop = asyncio.get_running_loop()
        delay, next_check = self.backoff[0], 0.0
        while True:
            ok = await self.flush()
            if loop.time() >= next_check:
                await self.check()
                next_check = loop.time() + self.health_every
            if ok:
                delay, timeout = self.backoff[0], max(0.0, next_check - loop.time())
            else:
                timeout, delay = delay, min(delay * 2, self.backoff[1])
            try:
                await asyncio.wait_for(self._wake.wait(), timeout)
            except TimeoutError:
                pass
            self._wake.clear()
