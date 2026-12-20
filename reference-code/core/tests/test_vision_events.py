import pytest

from gymcore.vision_events import (
    CameraEvent,
    IgnoredEvent,
    ModeEvent,
    RecordingEvent,
    RepEvent,
    RepRejectedEvent,
    SetIdleEvent,
    parse_event,
)

REP = {
    "type": "rep", "t": 1012.0, "exercise": "squat", "set": 1, "count": 3, "count_by_side": None, "partial": False,
    "partial_count": 0, "side": "right", "source": "3d", "t_start": 1010.0, "t_far": 1011.0, "t_end": 1012.0,
    "extreme": 82.5, "emitted_at": 1012.06, "latency_ms": 60.0, "received_at": 1012.07,
}  # fmt: skip


def test_rep_events_keep_what_core_uses_and_ignore_the_rest():
    e = parse_event(REP)
    assert isinstance(e, RepEvent)
    assert (e.exercise, e.set, e.count, e.partial, e.side, e.t_start, e.t_end) == ("squat", 1, 3, False, "right",
                                                                                   1010.0, 1012.0)  # fmt: skip


def test_per_side_rep():
    e = parse_event({**REP, "exercise": "curl", "side": "left", "count_by_side": {"left": 2, "right": 1}})
    assert e.side == "left" and e.count_by_side == {"left": 2, "right": 1}


def test_an_empty_side_is_no_side():
    """Vision sends side "" for an exercise it does not count per side; core stores NULL."""
    assert parse_event({**REP, "side": ""}).side is None
    rejected = {"type": "rep_rejected", "t": 5.0, "exercise": "squat", "set": 1, "reason": "x", "side": ""}
    assert parse_event(rejected).side is None


def test_every_event_type():
    rejected = {"type": "rep_rejected", "t": 5.0, "exercise": "squat", "set": 1, "t_start": 3.0,
                "code": "bar_drift", "reason": "bar drifted", "side": "left"}  # fmt: skip
    assert isinstance(parse_event(rejected), RepRejectedEvent) and parse_event(rejected).code == "bar_drift"
    idle = parse_event({"type": "set_idle", "t": 9.0, "exercise": "squat", "set": 2, "reason": "no_rep", "count": 5,
                        "count_by_side": None, "partial_count": 1})  # fmt: skip
    assert isinstance(idle, SetIdleEvent) and idle.set == 2 and idle.reason == "no_rep"
    cam = parse_event({"type": "camera", "t": 1.0, "camera": "front", "status": "no_frames", "fps": 0.0, "message": ""})
    assert isinstance(cam, CameraEvent) and cam.status == "no_frames"
    assert isinstance(parse_event({"type": "mode", "t": 1.0, "mode": "active", "exercise": "squat"}), ModeEvent)
    rec = parse_event({"type": "recording", "t": 30.0, "clip": "s/x", "camera": "side", "status": "saved",
                       "file": "s/x/side.h264", "t_start": 5.0, "t_end": 25.0, "frames": 600,
                       "message": ""})  # fmt: skip
    assert isinstance(rec, RecordingEvent) and rec.frames == 600 and rec.part == 1  # before vision sent parts
    rec = parse_event({"type": "recording", "t": 30.0, "clip": "s/x", "camera": "side", "status": "saved",
                       "file": "s/x/side-p2.h264", "t_start": 5.0, "t_end": 25.0, "part": 2})  # fmt: skip
    assert rec.part == 2
    with pytest.raises(ValueError):
        parse_event({"type": "recording", "t": 30.0, "clip": "s/x", "camera": "side", "status": "saved", "part": 0})
    with pytest.raises(ValueError):  # the recordings table takes side and front only
        parse_event({"type": "recording", "t": 30.0, "clip": "s/x", "camera": "top", "status": "saved"})


@pytest.mark.parametrize(
    "bad",
    [[1, 2], "rep", {"type": "rep", "t": 1.0}, {"t": 1.0}, {"type": 7, "t": 1.0}, {**REP, "set": "one"}],
)
def test_malformed_events_are_value_errors(bad):
    with pytest.raises(ValueError):
        parse_event(bad)


def test_event_types_core_does_not_know_yet_are_ignored():
    """Vision may add event types: core takes them without complaint (and without warnings in vision's log)."""
    e = parse_event({"type": "pose_debug", "t": 1.0, "anything": [1, 2]})
    assert isinstance(e, IgnoredEvent) and e.type == "pose_debug"


def test_a_rep_carries_visions_metrics_and_an_older_vision_none():
    by_check = {"lean_back": 12.0, "lockout": 158.0}
    assert parse_event({**REP, "metrics": by_check}).metrics == by_check
    assert parse_event(REP).metrics == {}
    assert parse_event({**REP, "metrics": None}).metrics == {}
    assert parse_event({**REP, "metrics": {"grip": "wide"}}).metrics == {"grip": "wide"}  # not refused: unused
    for not_an_object in ([1, 2], "x", 3, True):  # none either, rather than a 400 that loses the rep
        assert parse_event({**REP, "metrics": not_an_object}).metrics == {}
