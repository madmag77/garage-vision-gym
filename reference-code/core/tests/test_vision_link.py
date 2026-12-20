import httpx
import pytest

from gymcore.vision import HttpVision, VisionRejected, VisionUnavailable
from gymcore.vision_link import AUTH_WARNING, HEAD_BLOCKED_WARNING_S, REFUSED_WARNING_S, VisionLink

from fakes import Clock, FakeVision


def _vision_app(request: httpx.Request) -> httpx.Response:
    if request.url.path == "/control":
        body = request.read()
        if b"dance" in body:
            return httpx.Response(400, json={"error": "unknown mode 'dance'"})
        return httpx.Response(200, json={"ok": True})
    if request.url.path == "/health":
        return httpx.Response(200, json={"mode": "off", "exercise": None, "cameras": {}})
    if request.url.path == "/preview/side.jpg":
        return httpx.Response(200, content=b"\xff\xd8side", headers={"Content-Type": "image/jpeg"})
    return httpx.Response(404, json={"error": "no such preview"})


def _refused(request: httpx.Request) -> httpx.Response:
    raise httpx.ConnectError("connection refused", request=request)


async def test_http_vision_speaks_vision_lives_control_api():
    v = HttpVision("http://vision", transport=httpx.MockTransport(_vision_app))
    await v.control({"mode": "watching"})
    with pytest.raises(VisionRejected, match="dance"):
        await v.control({"mode": "dance"})
    assert (await v.health())["mode"] == "off"
    assert await v.preview("side") == b"\xff\xd8side"
    assert await v.preview("front") is None
    await v.aclose()


async def test_http_vision_unreachable():
    v = HttpVision("http://vision", transport=httpx.MockTransport(_refused))
    for call in (v.control({"mode": "off"}), v.health(), v.preview("side")):
        with pytest.raises(VisionUnavailable):
            await call
    await v.aclose()


async def test_commands_go_out_in_the_order_they_were_given():
    fake = FakeVision()
    link = VisionLink(fake)
    link.set_mode("active", "squat")
    link.send({"command": "record_start", "clip": "s/a", "t_from": 1.0})
    link.send({"command": "record_stop", "clip": "s/a", "t_to": 9.0, "discard": False})
    link.set_mode("off", None)
    assert await link.flush() is True
    assert fake.commands == [
        {"mode": "active", "exercise": "squat"},
        {"command": "record_start", "clip": "s/a", "t_from": 1.0},
        {"command": "record_stop", "clip": "s/a", "t_to": 9.0, "discard": False},
        {"mode": "off"},
    ]
    assert link.status()["mode"] == "off" and link.connected


async def test_while_vision_is_down_commands_wait_and_then_go_in_order():
    fake = FakeVision()
    link = VisionLink(fake)
    fake.down = True
    link.set_mode("watching", None)
    assert await link.flush() is False
    assert fake.commands == [] and not link.connected
    fake.down = False
    link.send({"command": "reset_set"})
    assert await link.flush() is True
    assert fake.commands == [{"mode": "watching"}, {"command": "reset_set"}]


async def test_a_rejected_command_is_dropped_and_the_rest_still_go():
    fake = FakeVision()
    fake.reject = {"record_stop"}
    link = VisionLink(fake)
    link.send({"command": "record_stop", "clip": "s/a", "t_to": 1.0, "discard": False})
    link.send({"command": "reset_set"})
    assert await link.flush() is True
    assert fake.commands == [{"command": "reset_set"}]


async def test_a_resent_command_still_queued_is_not_queued_again():
    """A save that keeps failing resends the open set's record_start every time: while vision is unreachable the
    queue holds one, and the order of the rest is kept."""
    fake = FakeVision()
    link = VisionLink(fake)
    fake.down = True
    start = {"command": "record_start", "clip": "s/a", "t_from": 1.0}
    for _ in range(100):
        link.resend(start)
        link.want("active", "squat")
    link.send({"command": "reset_set"})
    link.resend(start)
    assert await link.flush() is False and len(link._fifo) == 2
    fake.down = False
    assert await link.flush() is True
    assert fake.commands == [start, {"command": "reset_set"}]
    link.resend(start)  # sent: a new resend goes out again
    await link.flush()
    assert fake.commands == [start, {"command": "reset_set"}, start]


async def test_want_waits_for_the_first_health_check_and_sends_only_a_change():
    fake = FakeVision()  # vision-live starts with --mode off
    link = VisionLink(fake)
    link.want("active", "squat")
    link.want("active", "squat")
    assert await link.flush() is True and fake.commands == []  # vision's mode is not known yet
    await link.check()  # it is off: the wanted mode goes out at once
    assert fake.modes() == [("active", "squat")]
    link.want("active", "squat")
    link.want("watching", None)
    await link.flush()
    assert fake.modes() == [("active", "squat"), ("watching", None)]


async def test_a_restarted_core_does_not_resend_the_mode_vision_is_in():
    """Re-sending `active` to a vision already in it would start a new LiveCounter: its set reset mid-rep."""
    fake = FakeVision()
    fake.mode, fake.exercise = "active", "squat"  # vision kept counting while core restarted
    link = VisionLink(fake)
    link.want("active", "squat")  # what Core.start asks for after restoring the workout
    await link.flush()
    await link.check()
    await link.check()
    assert fake.commands == []


async def test_health_resends_the_mode_when_vision_restarted():
    fake = FakeVision()
    changes = []
    link = VisionLink(fake, on_change=lambda: changes.append(link.status()))
    link.set_mode("active", "squat")
    await link.flush()
    fake.mode, fake.exercise = "off", None  # vision-live restarted with --mode off
    await link.check()
    assert fake.modes() == [("active", "squat")]  # one mismatch may be a command still being applied
    await link.check()
    assert fake.modes() == [("active", "squat"), ("active", "squat")]
    assert link.status() == {
        "connected": True, "mode": "active", "exercise": "squat",
        "cameras": {"side": {"status": "ok", "message": ""}, "front": {"status": "ok", "message": ""}},
        "warning": None,
    }  # fmt: skip
    fake.down = True
    await link.check()
    assert link.status()["connected"] is False and changes[-1]["connected"] is False


async def test_events_refused_for_a_wrong_token_become_a_warning():
    fake = FakeVision()
    link = VisionLink(fake)
    await link.check()
    assert link.status()["warning"] is None
    fake.events = {"sent": 0, "auth_failed": 7, "auth_failing": True}  # vision's sender gets 401 from core
    await link.check()
    assert "GYM_API_TOKEN" in link.status()["warning"]
    fake.events = {"sent": 7, "auth_failed": 7, "auth_failing": False}
    await link.check()
    assert link.status()["warning"] is None


async def test_events_vision_dropped_because_core_refused_them_are_a_warning_for_some_minutes():
    """vision's /health counts the events it dropped after core answered 500 (events.refused): when that count grows,
    the warning says how many were dropped, until REFUSED_WARNING_S after the last one."""
    clock = Clock(1000.0)
    fake = FakeVision()
    link = VisionLink(fake, clock=clock)
    fake.events = {"refused": 2}  # dropped before core started (or before it last saw vision): not news
    await link.check()
    assert link.status()["warning"] is None
    fake.events = {"refused": 3}
    await link.check()
    assert link.status()["warning"] == "Vision dropped 1 event core refused: reps may be missing."
    clock.t += 60
    fake.events = {"refused": 5, "auth_failing": True}
    await link.check()
    assert link.status()["warning"] == AUTH_WARNING + " Vision dropped 3 events core refused: reps may be missing."
    fake.events = {"refused": 5}
    clock.t += REFUSED_WARNING_S - 1
    await link.check()
    assert link.status()["warning"] == "Vision dropped 3 events core refused: reps may be missing."
    clock.t += 1
    await link.check()
    assert link.status()["warning"] is None
    fake.events = {"refused": 1}  # vision restarted (its count starts again) and dropped one since
    await link.check()
    assert link.status()["warning"] == "Vision dropped 1 event core refused: reps may be missing."


@pytest.mark.parametrize(("status", "how"), [
    (500, "a mode event core refuses"),
    (503, "a rep event core has not taken (HTTP 503)"),
    (None, "a rep event core has not taken (no answer)"),
])  # fmt: skip
async def test_events_stuck_behind_one_core_does_not_take_are_a_warning_after_30_s(status, how):
    """vision never drops a mode event core refuses (nor any event core answers 503 or not at all): every event
    behind it waits. Its /health says for how long the head has been failing: past HEAD_BLOCKED_WARNING_S that is a
    warning, whatever the event, until it goes."""
    fake = FakeVision()
    link = VisionLink(fake)
    kind = "mode" if status == 500 else "rep"
    fake.events = {"refused": 0, "head_blocked_s": HEAD_BLOCKED_WARNING_S - 1, "head_type": kind, "head_status": status}
    await link.check()
    assert link.status()["warning"] is None
    fake.events = {**fake.events, "head_blocked_s": HEAD_BLOCKED_WARNING_S}
    await link.check()
    assert link.status()["warning"] == f"Vision's events are stuck behind {how}: reps are not arriving."
    fake.events = {**fake.events, "head_blocked_s": HEAD_BLOCKED_WARNING_S + 60}  # the same text: no new broadcast
    changes = []
    link.on_change = lambda: changes.append(1)
    await link.check()
    assert changes == []
    fake.events = {**fake.events, "auth_failing": True}  # a wrong token says it all
    await link.check()
    assert link.status()["warning"] == AUTH_WARNING
    fake.events = {"refused": 0, "head_blocked_s": None, "head_type": None, "head_status": None}
    await link.check()
    assert link.status()["warning"] is None


async def test_events_vision_dropped_from_its_full_queue_are_a_warning_for_some_minutes():
    """vision drops its oldest events when its queue is full (events.dropped): its growth is a warning, as for
    events.refused, until REFUSED_WARNING_S after the last one, together with the refused ones."""
    clock = Clock(1000.0)
    fake = FakeVision()
    link = VisionLink(fake, clock=clock)
    fake.events = {"refused": 0, "dropped": 4}  # before core saw vision: not news
    await link.check()
    assert link.status()["warning"] is None
    fake.events = {"refused": 1, "dropped": 7}
    await link.check()
    assert link.status()["warning"] == (
        "Vision dropped 1 event core refused: reps may be missing. "
        "Vision's event queue was full: it dropped 3 events, reps may be missing."
    )
    clock.t += REFUSED_WARNING_S
    await link.check()
    assert link.status()["warning"] is None


@pytest.mark.parametrize("counter", ["refused", "dropped"])
async def test_a_restarted_vision_s_counts_are_all_new_even_when_not_smaller(counter):
    """A restarted vision counts from 0 again: when its boot_id changes, all of its count is new, even when it is
    not smaller than the old process's. Only the very first count core sees is not news."""
    clock = Clock(1000.0)
    fake = FakeVision()
    link = VisionLink(fake, clock=clock)
    fake.events = {counter: 3}  # core's first sample: not news
    await link.check()
    assert link.status()["warning"] is None
    fake.boot_id, fake.events = "vision-2", {counter: 3}  # vision restarted and dropped 3 since
    await link.check()
    assert link.status()["warning"] is not None and " 3 events" in link.status()["warning"]
    fake.events = {counter: 4}  # the same process: one more
    await link.check()
    assert " 4 events" in link.status()["warning"]
    clock.t += REFUSED_WARNING_S
    fake.boot_id, fake.events = "vision-3", {counter: 0}
    await link.check()
    assert link.status()["warning"] is None


async def test_camera_events_update_the_status():
    link = VisionLink(FakeVision())
    changes = []
    link.on_change = lambda: changes.append(1)
    link.note_camera("front", "no_frames", "no packets for 3 s")
    link.note_camera("front", "no_frames", "no packets for 3 s")
    assert link.status()["cameras"]["front"] == {"status": "no_frames", "message": "no packets for 3 s"}
    assert changes == [1]


async def test_an_unreachable_vision_shows_no_stale_mode_cameras_or_warning():
    fake = FakeVision()
    link = VisionLink(fake)
    link.set_mode("active", "squat")
    await link.flush()
    fake.events = {"auth_failing": True}
    await link.check()
    assert link.status()["warning"] is not None
    fake.down = True
    await link.check()
    assert link.status() == {"connected": False, "mode": None, "exercise": None, "cameras": {}, "warning": None}
    assert (link.mode, link.exercise) == ("active", "squat")  # still what core last knew, for want()
    fake.down = False
    fake.events = {}
    await link.check()
    assert link.status()["connected"] is True and link.status()["mode"] == "active"
