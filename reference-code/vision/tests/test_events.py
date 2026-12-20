import json
import logging
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from gymvision.cli import main
from gymvision.counter import REJECT_CODES, Rep
from gymvision.live.counter import RepCounted, RepRejected, SetIdle
from gymvision.live.events import (
    EVENTS_PATH,
    REFUSED_RETRIES,
    HttpSink,
    ListSink,
    format_event,
    latency_summary,
    make_sink,
    serve_events,
    to_event,
)

from h264 import free_port

REP = Rep(index=3, t_start=10.0, t_far=11.0, t_end=12.0, extreme=82.5, partial=False)


def test_rep_event_fields_and_latency():
    e = to_event(RepCounted(12.0, 1, 3, 0, REP, "right", "3d"), "squat", now=12.064)
    assert e["type"] == "rep" and e["exercise"] == "squat" and e["set"] == 1 and e["count"] == 3
    assert e["t_far"] == 11.0 and "t_bottom" not in e and e["source"] == "3d" and e["partial"] is False
    assert e["latency_ms"] == pytest.approx(64.0)
    json.dumps(e)


def test_other_events():
    rejected = to_event(RepRejected(12.0, 1, 10.0, "bar drifted", "left", "bar_drift"), "deadlift", now=12.1)
    assert rejected["type"] == "rep_rejected" and rejected["reason"] == "bar drifted"
    assert rejected["code"] == "bar_drift" and "[bar_drift]" in format_event(rejected)
    assert {"too_short", "bar_drift", "outside_image"} <= set(REJECT_CODES)
    idle = to_event(SetIdle(20.0, 2, "no_rep", 5, 1), "squat", now=20.0)
    assert idle == {
        "type": "set_idle", "t": 20.0, "exercise": "squat", "set": 2, "reason": "no_rep", "count": 5,
        "count_by_side": None, "partial_count": 1, "emitted_at": 20.0,
    }  # fmt: skip
    assert "set 1: 3 reps" in format_event(to_event(RepCounted(12.0, 1, 3, 0, REP, "right", "3d"), "squat", 12.05))
    row = to_event(RepCounted(12.0, 1, 7, 0, REP, "right", "2d", {"left": 6, "right": 1}), "dumbbell_row", 12.05)
    assert row["count_by_side"] == {"left": 6, "right": 1} and "L 6 / R 1" in format_event(row)


def _consumer():
    got, lock = [], threading.Lock()

    def on_event(event):
        with lock:
            got.append(event)

    port = free_port()
    return got, port, lambda: serve_events(port, on_event, host="127.0.0.1")


def _wait(cond, timeout=5.0):
    deadline = time.monotonic() + timeout
    while not cond() and time.monotonic() < deadline:
        time.sleep(0.01)
    return cond()


def test_http_sink_delivers_in_order_to_the_stub_consumer():
    got, port, start = _consumer()
    server = start()
    sink = HttpSink(f"http://127.0.0.1:{port}{EVENTS_PATH}")
    for i in range(5):
        sink.send({"type": "mode", "t": float(i), "mode": "watching", "exercise": None})
    assert _wait(lambda: len(got) == 5)
    assert [e["t"] for e in got] == [0.0, 1.0, 2.0, 3.0, 4.0] and all("received_at" in e for e in got)
    sink.close()
    server.shutdown()
    server.server_close()


def test_http_sink_keeps_events_while_core_is_down():
    got, port, start = _consumer()
    sink = HttpSink(f"http://127.0.0.1:{port}{EVENTS_PATH}", backoff=(0.05, 0.1))
    sink.send({"type": "mode", "t": 1.0, "mode": "active", "exercise": "squat"})
    time.sleep(0.3)
    assert sink.stats["retries"] >= 1
    server = start()
    assert _wait(lambda: len(got) == 1)
    sink.close()
    server.shutdown()
    server.server_close()


def test_http_sink_drops_events_core_rejects_and_the_oldest_when_full():
    statuses = iter([400, 204])
    sink = HttpSink("http://unused", post=lambda url, event, timeout: next(statuses))
    sink.send({"type": "bad"})
    sink.send({"type": "mode"})
    assert _wait(lambda: sink.stats["sent"] == 1)
    assert sink.stats["rejected"] == 1
    sink.close()
    blocked = threading.Event()
    slow = HttpSink("http://unused", max_queue=2, post=lambda *a: blocked.wait(5.0) and 204)
    for i in range(5):
        slow.send({"type": "mode", "t": i})
    assert slow.stats["dropped"] >= 2
    blocked.set()
    slow.close()


class _FlakyCore:
    """A raw TCP listener standing in for core: replies `garbage` to every request until good is set, then 204 and
    keeps the event."""

    def __init__(self, garbage: bytes):
        import socket

        self.garbage, self.good, self.got = garbage, threading.Event(), []
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(8)
        self.port = self.sock.getsockname()[1]
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self):
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            with conn:
                data = conn.recv(65536)
                if not self.good.is_set():
                    conn.sendall(self.garbage)
                    continue
                head, _, body = data.partition(b"\r\n\r\n")
                lines = head.split(b"\r\n")
                length = int(next(line.split(b":")[1] for line in lines if line.lower().startswith(b"content-length")))
                while len(body) < length:
                    body += conn.recv(65536)
                self.got.append(json.loads(body))
                conn.sendall(b"HTTP/1.1 204 No Content\r\nConnection: close\r\n\r\n")


@pytest.mark.parametrize("garbage", [b"hello\r\n", b"HTTP/1.1 2000000 OK\r\n\r\n", b"HTTP/1.1 200 " + b"x" * 70000])
def test_http_sink_survives_a_core_that_answers_garbage(garbage):
    """BadStatusLine, LineTooLong and the like are not OSErrors: the sender must keep retrying, not die."""
    core = _FlakyCore(garbage)
    sink = HttpSink(f"http://127.0.0.1:{core.port}{EVENTS_PATH}", backoff=(0.02, 0.05))
    sink.send({"type": "mode", "t": 1.0})
    assert _wait(lambda: sink.stats["retries"] >= 2)
    assert sink._thread.is_alive() and sink.last_error
    sink.send({"type": "mode", "t": 2.0})
    core.good.set()
    assert _wait(lambda: len(core.got) == 2 and sink.stats["sent"] == 2)  # sent counts once the 204 is read
    assert [e["t"] for e in core.got] == [1.0, 2.0]
    sink.close()
    core.sock.close()


def test_http_sink_retries_when_post_raises_something_other_than_an_oserror(caplog):
    import http.client

    failures = [http.client.IncompleteRead(b""), ValueError("bad"), http.client.BadStatusLine("x")]

    def post(url, event, timeout):
        if failures:
            raise failures.pop(0)
        return 204

    sink = HttpSink("http://unused", backoff=(0.01, 0.02), post=post)
    with caplog.at_level(logging.WARNING, logger="gymvision.live.events"):
        sink.send({"type": "rep", "t": 1.0})
        sink.send({"type": "rep", "t": 2.0})
        assert _wait(lambda: sink.stats["sent"] == 2)
    assert sink._thread.is_alive() and sink.stats["retries"] == 3
    assert any("IncompleteRead" in r.getMessage() for r in caplog.records)
    sink.close()


def _answers(sink_answers):
    """A post that answers the event of each type from its own list (the last answer repeats), counting the tries."""
    tries: dict[str, int] = {}

    def post(url, event, timeout):
        kind = event["type"]
        tries[kind] = tries.get(kind, 0) + 1
        answers = sink_answers[kind]
        return answers[min(tries[kind], len(answers)) - 1]

    return post, tries


def test_an_event_core_keeps_refusing_with_a_500_is_dropped_after_a_few_tries_and_the_next_goes(caplog):
    """A 500 is core up but Postgres refusing the save (not an outage): retried REFUSED_RETRIES times, then dropped
    with one error naming the event and core's reason, so the events behind it are not held up for ever."""
    reason = "could not save the change, nothing was changed; the database refused it: IntegrityError"
    post, tries = _answers({"rep": [(500, reason)], "set_idle": [204]})
    sink = HttpSink("http://unused", backoff=(0.001, 0.002), post=post)
    with caplog.at_level(logging.WARNING, logger="gymvision.live.events"):
        sink.send({"type": "rep", "t": 1.0})
        sink.send({"type": "set_idle", "t": 2.0})
        assert _wait(lambda: sink.stats["sent"] == 1)
    sink.close()
    assert tries == {"rep": 1 + REFUSED_RETRIES, "set_idle": 1}
    assert sink.stats["refused"] == 1 and sink.stats["rejected"] == 0
    errors = [r.getMessage() for r in caplog.records if r.levelno >= logging.ERROR]
    assert len(errors) == 1 and "rep" in errors[0] and reason in errors[0] and "dropped" in errors[0]


def test_a_mode_event_core_refuses_is_never_dropped_and_logged_when_the_backoff_reaches_its_maximum(caplog):
    """A dropped mode event would leave core with the old set number and counts (it could ignore the new counter's
    reps as resends), so a 500 for a mode event is retried for as long as it lasts, like an outage. It is logged as
    an error when the backoff reaches its maximum, not on every try."""
    reason = "could not save the change, nothing was changed; the database refused it: IntegrityError"
    post, tries = _answers({"mode": [(500, reason)] * (3 * REFUSED_RETRIES) + [204], "set_idle": [204]})
    sink = HttpSink("http://unused", backoff=(0.001, 0.004), post=post)
    with caplog.at_level(logging.WARNING, logger="gymvision.live.events"):
        sink.send({"type": "mode", "t": 1.0, "mode": "active", "exercise": "squat"})
        sink.send({"type": "set_idle", "t": 2.0})
        assert _wait(lambda: sink.stats["sent"] == 2)
    sink.close()
    assert tries == {"mode": 3 * REFUSED_RETRIES + 1, "set_idle": 1}
    assert sink.stats["refused"] == 0 and sink.stats["retries"] == 3 * REFUSED_RETRIES
    errors = [r.getMessage() for r in caplog.records if r.levelno >= logging.ERROR]
    assert len(errors) == 1 and "mode" in errors[0] and reason in errors[0]


class _Clock:
    def __init__(self, t: float = 100.0) -> None:
        self.t = t

    def __call__(self) -> float:
        return self.t


@pytest.mark.parametrize(("answer", "status"), [((500, "refused"), 500), (503, 503), (None, None)])
def test_how_long_the_head_event_has_been_failing_is_in_the_stats(answer, status):
    """/health's events say what holds the queue up (a mode event core keeps refusing is never dropped, nor is any
    event while core answers 503 or not at all): head_blocked_s, the seconds since the head event's first failed
    try (null while nothing is failing), head_type and head_status (core's last answer to it; null: no answer)."""
    clock, good, tries = _Clock(), threading.Event(), []

    def post(url, event, timeout):
        if good.is_set():
            return 204
        tries.append(1)
        if len(tries) <= 3:  # each of the first three failed tries takes 10 s (a slow core); later ones none
            clock.t += 10.0
        if answer is None:
            raise ConnectionRefusedError("core is down")
        return answer

    sink = HttpSink("http://unused", backoff=(0.001, 0.002), post=post, clock=clock)
    try:
        assert sink.stats["head_blocked_s"] is None and sink.stats["head_type"] is None
        sink.send({"type": "mode", "t": 1.0, "mode": "active", "exercise": "squat"})
        sink.send({"type": "rep", "t": 2.0})
        assert _wait(lambda: sink.stats["retries"] >= 3)  # the clock stands still from here
        clock.t += 45.0
        stats = sink.stats
        # from the first failed try (answered at 110.0), not from the last (130.0): 20 s of retries, then 45 s
        assert stats["head_blocked_s"] == 65.0 and stats["head_type"] == "mode" and stats["head_status"] == status
        good.set()
        assert _wait(lambda: sink.stats["sent"] == 2)
        assert sink.stats["head_blocked_s"] is None and sink.stats["head_type"] is None
    finally:
        sink.close()


@pytest.mark.parametrize("status", [503, 502, 504])
def test_an_outage_or_a_proxy_5xx_is_retried_for_as_long_as_it_lasts(status):
    post, tries = _answers({"rep": [status] * (3 * REFUSED_RETRIES) + [204], "set_idle": [204]})
    sink = HttpSink("http://unused", backoff=(0.001, 0.002), post=post)
    sink.send({"type": "rep", "t": 1.0})
    sink.send({"type": "set_idle", "t": 2.0})
    assert _wait(lambda: sink.stats["sent"] == 2)
    sink.close()
    assert tries == {"rep": 3 * REFUSED_RETRIES + 1, "set_idle": 1}
    assert sink.stats["refused"] == 0 and sink.stats["retries"] == 3 * REFUSED_RETRIES


def test_the_reason_in_the_error_is_cores_detail():
    """Through real HTTP: core answers 500 with {"detail": ...}; the sink logs the detail."""
    detail = "could not save the change, nothing was changed; the database refused it: DataError"

    class Refusing(BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            self.rfile.read(int(self.headers["Content-Length"]))
            body = json.dumps({"detail": detail}).encode()
            self.send_response(500)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Refusing)
    threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True).start()
    sink = HttpSink(f"http://127.0.0.1:{server.server_address[1]}{EVENTS_PATH}", backoff=(0.001, 0.002))
    try:
        sink.send({"type": "rep", "t": 1.0})
        assert _wait(lambda: sink.stats["refused"] == 1)
        assert detail in sink.last_error and "rep" in sink.last_error
    finally:
        sink.close()
        server.shutdown()
        server.server_close()


def test_the_stub_consumer_rejects_what_is_not_an_event():
    import urllib.error
    import urllib.request

    got, port, start = _consumer()
    server = start()
    req = urllib.request.Request(f"http://127.0.0.1:{port}{EVENTS_PATH}", data=b"[1, 2]", method="POST")
    with pytest.raises(urllib.error.HTTPError) as err:
        urllib.request.urlopen(req, timeout=2)
    err.value.close()
    assert err.value.code == 400 and got == []
    server.shutdown()
    server.server_close()


def test_make_sink():
    assert isinstance(make_sink("http://core:8000/internal/vision/events"), HttpSink)
    assert isinstance(make_sink("none"), ListSink)


def _rep_log(path, e2e_ms):
    lines = []
    for i, ms in enumerate(e2e_ms):
        t = 100.0 + i
        lines.append({"type": "rep", "t": t, "latency_ms": ms - 2.0, "received_at": t + ms / 1000})
    lines.append({"type": "mode", "t": 99.0, "mode": "active", "received_at": 99.0})
    path.write_text("".join(json.dumps(x) + "\n" for x in lines))
    return path


def test_latency_summary_and_command(tmp_path, capsys):
    log = _rep_log(tmp_path / "a.jsonl", [50] * 19 + [90])
    s = latency_summary([json.loads(x) for x in log.read_text().splitlines()])
    assert s["reps"] == 20 and s["e2e_p50_ms"] == pytest.approx(50.0) and s["e2e_max_ms"] == pytest.approx(90.0)
    assert main(["latency", str(tmp_path / "a.jsonl"), "--budget-ms", "100"]) == 0
    assert main(["latency", str(_rep_log(tmp_path / "b.jsonl", [50, 150, 150])), "--budget-ms", "100"]) == 1
    assert "p95" in capsys.readouterr().out


def test_a_rep_event_carries_its_metrics():
    counted = RepCounted(12.0, 1, 3, 0, REP, "left", "2d", {"left": 3, "right": 0}, {"torso_rise": 11.5})
    e = to_event(counted, "dumbbell_row", now=12.05)
    assert e["metrics"] == {"torso_rise": 11.5}
    json.dumps(e)
    assert to_event(RepCounted(12.0, 1, 3, 0, REP, "right", "3d"), "squat", now=12.05)["metrics"] == {}
