"""Events from vision to core (POST /internal/vision/events), the stub consumer M2 ships, and latency reports.

The event contract (M3's core implements the same endpoint): one JSON object per request; core answers 2xx, and 4xx
means "bad event, don't resend" (except 401/403: a token mismatch, retried until fixed). Times are Unix seconds on
the box's clock. Types: `rep`, `rep_rejected`, `set_idle`, `camera` (health) and `mode` (fields: see to_event,
camera_event, mode_event and vision/README.md).

- `set` is vision's own set number. It restarts at 1 on every mode change (every `mode` event, including a change to
  `active` with another exercise, or the same one again) and goes up by one when a set with reps ends. Core must not
  use it as its own set id: pair it with the latest `mode` event.
- `rep` carries the rep's phases: `t_start`, `t_far` (time of the extreme farthest from the rest position: squat:
  bottom, deadlift: lockout, curl/press: top) and `t_end`.
- `rep` carries `metrics`: the exercise's form checks by name (exercises.yaml `checks`), each a number or null,
  e.g. `{"lean_back": 12.0, "lockout": 158.0}`; `{}` for an exercise without checks.
- `rep_rejected` has a stable `code` (REJECT_CODES: `started_far`, `too_short`, `too_long`, `return_not_seen`,
  `short_phase`, `bar_drift`, `outside_image`, `posture`, `frame_edge`, `too_close`) next to `reason`, free text for
  people that may change.
- `set_idle` is advisory. It says vision's counter reset after a set with reps (`no_rep`: 8 s without a rep, or
  the exercise's `set_gap_seconds`; `person_absent`; or `command`: a mode change or reset_set). Core owns the set
  state machine (spec §5) and decides what a `set_idle` means for its sets.
"""

from __future__ import annotations

import functools
import json
import logging
import threading
import time
import urllib.error
import urllib.request
from collections import deque
from collections.abc import Callable
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import numpy as np

from gymvision.live.counter import CounterEvent, RepCounted, RepRejected, SetIdle

EVENTS_PATH = "/internal/vision/events"
log = logging.getLogger(__name__)
AUTH_REFUSED = (401, 403)  # vision's token does not match core's
REFUSED = 500  # core is up but refused the event (Postgres refused the save): not an outage
REFUSED_RETRIES = 5  # a refused event is retried this many times, then dropped (a mode event never is)


def to_event(e: CounterEvent, exercise: str, now: float) -> dict:
    if isinstance(e, RepCounted):
        return {
            "type": "rep", "t": float(e.t), "exercise": exercise, "set": int(e.set_index), "count": int(e.count),
            "count_by_side": e.count_by_side, "partial": bool(e.rep.partial), "partial_count": int(e.partial_count),
            "side": e.side, "source": e.source,
            "t_start": float(e.rep.t_start), "t_far": float(e.rep.t_far), "t_end": float(e.rep.t_end),
            "extreme": round(float(e.rep.extreme), 2), "metrics": dict(e.metrics), "emitted_at": now,
            "latency_ms": round((now - e.t) * 1000, 1),
        }  # fmt: skip
    if isinstance(e, RepRejected):
        return {
            "type": "rep_rejected", "t": float(e.t), "exercise": exercise, "set": int(e.set_index),
            "t_start": float(e.t_start), "code": e.code, "reason": e.reason, "side": e.side, "emitted_at": now,
        }  # fmt: skip
    if isinstance(e, SetIdle):
        return {
            "type": "set_idle", "t": float(e.t), "exercise": exercise, "set": int(e.set_index), "reason": e.reason,
            "count": int(e.count), "count_by_side": e.count_by_side, "partial_count": int(e.partial_count),
            "emitted_at": now,
        }  # fmt: skip
    raise TypeError(f"not a counter event: {e!r}")


def camera_event(h) -> dict:
    """h: a worker.CameraHealth."""
    return {
        "type": "camera", "t": h.t, "camera": h.camera, "status": h.status, "fps": h.fps, "dropped": h.dropped,
        "det_every": h.det_every, "age_p50_ms": h.age_p50_ms, "age_p95_ms": h.age_p95_ms, "message": h.message,
        "source": h.source,
    }  # fmt: skip


def mode_event(mode: str, exercise: str | None, t: float) -> dict:
    return {"type": "mode", "t": t, "mode": mode, "exercise": exercise}


def _reason(body: bytes) -> str:
    """Core's reason for an error answer: FastAPI's {"detail": "..."}, else the body's text (shortened)."""
    text = body.decode("utf-8", "replace").strip()
    try:
        detail = json.loads(text).get("detail")
    except (ValueError, AttributeError):
        detail = None
    return detail if isinstance(detail, str) else text[:500]


def _post_json(url: str, event: dict, timeout: float, headers: dict[str, str] | None = None) -> tuple[int, str]:
    """POST one event: (HTTP status, core's reason for an error answer, else "")."""
    req = urllib.request.Request(
        url, data=json.dumps(event).encode(), headers={"Content-Type": "application/json", **(headers or {})},
        method="POST",
    )  # fmt: skip
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, ""
    except urllib.error.HTTPError as exc:
        try:
            return exc.code, _reason(exc.read(4096))
        except Exception:  # the body could not be read: the status is what counts
            return exc.code, ""
        finally:
            exc.close()  # it holds the connection


class HttpSink:
    """Sends events to core in order from a background thread, so the frame loop never waits for core. While core is
    unreachable (or answers 5xx, or with something that is not valid HTTP) the event at the head is retried with
    backoff (so is a 401/403); events core rejects (other 4xx) are dropped; when more than max_queue are waiting,
    the oldest go.

    A 500 is core itself refusing the event (Postgres is up but refused the save; an outage is a 503): it is retried
    REFUSED_RETRIES times with the same backoff, then dropped with one error naming the event and core's reason, so
    one event Postgres always refuses does not hold up every event behind it. A 502/503/504 (an outage, or a proxy,
    or core unable to try the event: its state is unknown) is retried for as long as it lasts.

    A `mode` event is never given up on, not even after 500s: without it core keeps the old counter's set number and
    counts and could take the new counter's reps for resends. It is retried like an outage, and logged as an error
    once the backoff reaches its maximum (not on every try).

    A 401/403 means vision's token does not match core's: it is logged as an error every time and retried like an
    outage, so the events wait for a fixed token instead of being lost; `stats["auth_failing"]` says so in `/health`.
    Other 4xx are logged as warnings and dropped.

    Whatever holds the queue up is in `stats` too (core turns it into a warning): `head_blocked_s` is how long the
    event at the head has been failing (seconds since its first failed try; None while it is not), `head_type` its
    type and `head_status` core's last answer to it (None: no answer). `dropped` counts the oldest events dropped
    from a full queue."""

    def __init__(
        self,
        url: str,
        max_queue: int = 1000,
        timeout: float = 2.0,
        backoff: tuple[float, float] = (0.2, 5.0),
        post: Callable[[str, dict, float], int | tuple[int, str]] | None = None,
        headers: dict[str, str] | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.url, self.max_queue, self.timeout, self.backoff, self._clock = url, max_queue, timeout, backoff, clock
        self._post = post or functools.partial(_post_json, headers=headers)
        self._q: deque[dict] = deque()
        self._cond = threading.Condition()
        self._closed = False
        self._abandon = threading.Event()
        self._stats = {"sent": 0, "rejected": 0, "refused": 0, "dropped": 0, "retries": 0, "auth_failed": 0,
                       "auth_failing": False}  # fmt: skip
        # the head event's first failed try (self._clock), its type and core's last answer to it, while it fails
        self._head: tuple[float, str | None, int | None] | None = None
        self.last_error: str | None = None
        self._thread = threading.Thread(target=self._run, name="events", daemon=True)
        self._thread.start()

    @property
    def stats(self) -> dict:
        """The counters, and what holds the queue up (head_blocked_s, head_type, head_status), for /health."""
        head = self._head
        if head is None:
            return {**self._stats, "head_blocked_s": None, "head_type": None, "head_status": None}
        since, kind, status = head
        return {**self._stats, "head_blocked_s": round(self._clock() - since, 1), "head_type": kind,
                "head_status": status}  # fmt: skip

    def send(self, event: dict) -> None:
        with self._cond:
            if len(self._q) >= self.max_queue:
                self._q.popleft()
                self._stats["dropped"] += 1
            self._q.append(event)
            self._cond.notify()

    def _run(self) -> None:
        delay = self.backoff[0]
        refused, refused_event = 0, None  # how many times core answered 500 to the event at the head
        stuck_logged = False  # the head is a mode event core refuses, and that was logged
        while True:
            with self._cond:
                self._cond.wait_for(lambda: self._q or self._closed)
                if not self._q:
                    return
                event = self._q[0]
            if event is not refused_event:
                refused, refused_event, stuck_logged, self._head = 0, event, False, None
            is_mode = event.get("type") == "mode"
            reason = ""
            try:
                answer = self._post(self.url, event, self.timeout)
                status, reason = answer if isinstance(answer, tuple) else (answer, "")
            except OSError as exc:  # core is down or slow: quiet, it is retried
                status, self.last_error = None, str(exc)
            except Exception as exc:  # a garbled answer (BadStatusLine, IncompleteRead, ...)
                status, self.last_error = None, f"{type(exc).__name__}: {exc}"
                log.warning("sending a %s event to core failed (%s); retrying", event.get("type"), self.last_error)
            if status == REFUSED:
                refused += 1
            if status in AUTH_REFUSED:  # a token mismatch: say so every time, keep the events for a fixed token
                self._stats["auth_failed"] += 1
                self._stats["auth_failing"] = True
                self.last_error = f"core refused the events: HTTP {status}: GYM_API_TOKEN differs from core's"
                log.error("%s (%d event(s) waiting)", self.last_error, len(self._q))
            give_up = status == REFUSED and refused > REFUSED_RETRIES and not is_mode
            if status is None or (status >= 500 and not give_up) or status in AUTH_REFUSED:
                self._stats["retries"] += 1
                since = self._head[0] if self._head is not None else self._clock()
                self._head = (since, event.get("type"), status)
                if status == REFUSED and is_mode:
                    self.last_error = f"core refused a mode event {refused} times: HTTP {status}: {reason}"
                    if delay >= self.backoff[1] and not stuck_logged:
                        stuck_logged = True
                        log.error("%s; retrying until core takes it (%d event(s) waiting)", self.last_error,
                                  len(self._q))  # fmt: skip
                if self._abandon.wait(delay):
                    return
                delay = min(delay * 2, self.backoff[1])
                continue
            delay, refused_event, self._head = self.backoff[0], None, None
            self._stats["auth_failing"] = False
            with self._cond:
                if self._q and self._q[0] is event:
                    self._q.popleft()
            if 200 <= status < 300:
                self._stats["sent"] += 1
            elif give_up:
                self._stats["refused"] += 1
                self.last_error = f"core refused a {event.get('type')} event {refused} times: HTTP {status}: {reason}"
                log.error("%s; dropped", self.last_error)
            else:
                self._stats["rejected"] += 1
                self.last_error = f"core rejected a {event.get('type')} event: HTTP {status}"
                log.warning("%s; dropped", self.last_error)

    def close(self, timeout: float = 2.0) -> None:
        """Flush for up to `timeout` seconds, then give up on what is left."""
        with self._cond:
            self._closed = True
            self._cond.notify_all()
        self._thread.join(timeout)
        self._abandon.set()


class StdoutSink:
    def __init__(self) -> None:
        self.stats = {"sent": 0}

    def send(self, event: dict) -> None:
        print(json.dumps(event), flush=True)
        self.stats["sent"] += 1

    def close(self, timeout: float = 0.0) -> None:
        pass


class ListSink:
    def __init__(self) -> None:
        self.events: list[dict] = []
        self.stats = {"sent": 0}

    def send(self, event: dict) -> None:
        self.events.append(event)
        self.stats["sent"] += 1

    def close(self, timeout: float = 0.0) -> None:
        pass


def make_sink(spec: str, token: str | None = None):
    """http(s)://... -> HttpSink (with `Authorization: Bearer <token>` when a token is given; core requires it);
    "-" -> stdout (JSON lines); "none" -> kept in memory only."""
    if spec.startswith(("http://", "https://")):
        return HttpSink(spec, headers={"Authorization": f"Bearer {token}"} if token else None)
    if spec == "-":
        return StdoutSink()
    if spec == "none":
        return ListSink()
    raise ValueError(f"unknown events target {spec!r}; expected an http URL, - or none")


class _EventHandler(BaseHTTPRequestHandler):
    def do_POST(self) -> None:  # noqa: N802
        if self.path != EVENTS_PATH:
            self.send_error(404)
            return
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        try:
            event = json.loads(body)
        except ValueError:
            event = None
        if not isinstance(event, dict) or "type" not in event:
            self.send_error(400, "expected one JSON event object with a type")
            return
        event["received_at"] = time.time()
        self.server.on_event(event)
        self.send_response(204)
        self.end_headers()

    def log_message(self, *args) -> None:
        pass


def serve_events(port: int, on_event: Callable[[dict], None], host: str = "0.0.0.0") -> ThreadingHTTPServer:
    """The stub consumer: core's POST /internal/vision/events, in a background thread. Adds received_at."""
    server = ThreadingHTTPServer((host, port), _EventHandler)
    server.on_event = on_event
    threading.Thread(target=server.serve_forever, args=(0.1,), name="events-server", daemon=True).start()
    return server


def format_event(e: dict) -> str:
    when = datetime.fromtimestamp(e.get("t") or 0).strftime("%H:%M:%S.%f")[:-3]
    kind = e.get("type")
    if kind == "rep":
        partial = " PARTIAL" if e["partial"] else ""
        by_side = e.get("count_by_side")
        arms = f" (L {by_side['left']} / R {by_side['right']})" if by_side else ""
        detail = (
            f"{e['exercise']} set {e['set']}: {e['count']} reps{arms} (+{e['partial_count']} partial){partial}, "
            f"{e['side']} side from {e['source']}, latency {e['latency_ms']:.0f} ms"
        )
    elif kind == "rep_rejected":
        detail = f"{e['exercise']} set {e['set']}: [{e.get('code')}] {e['reason']}"
    elif kind == "set_idle":
        n, partial = e["count"], e["partial_count"]
        detail = f"{e['exercise']} set {e['set']} ended ({e['reason']}): {n} reps (+{partial} partial)"
    elif kind == "camera":
        detail = f"{e['camera']} {e['status']} {e['fps']} fps, det every {e['det_every']}, {e['message']}".rstrip(", ")
    elif kind == "mode":
        detail = f"{e['mode']} {e.get('exercise') or ''}".rstrip()
    else:
        detail = json.dumps(e)
    return f"{when} {kind:<12} {detail}"


def _pct(values, q):
    return float(np.percentile(values, q)) if values else None


def latency_summary(events: list[dict]) -> dict:
    """Over rep events: latency_ms (capture -> emitted by vision) and, where the consumer stamped received_at,
    capture -> received by the consumer."""
    reps = [e for e in events if e.get("type") == "rep"]
    emit = [e["latency_ms"] for e in reps]
    e2e = [(e["received_at"] - e["t"]) * 1000 for e in reps if "received_at" in e]
    return {
        "reps": len(reps),
        "emit_p50_ms": _pct(emit, 50), "emit_p95_ms": _pct(emit, 95),
        "e2e_p50_ms": _pct(e2e, 50), "e2e_p95_ms": _pct(e2e, 95), "e2e_max_ms": max(e2e) if e2e else None,
    }  # fmt: skip
