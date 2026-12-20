import errno
import http.server
import logging
import os
import re
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from gymcapture import display
from gymcapture.display import (
    HealthPoller,
    InputWatcher,
    Screen,
    core_origin,
    decide,
    fetch_health,
    is_pointer_or_keyboard,
    parse_bitmap,
    parse_health,
    parse_outputs,
    run,
    wayland_env,
)

T = 600.0  # the idle timeout in these tests
PI = Path(__file__).resolve().parents[1]

# --- the decision ----------------------------------------------------------------------------------------------


def test_the_screen_stays_on_until_both_input_and_session_have_been_idle_for_the_timeout():
    assert decide(now=1000, last_input_t=1000 - T + 1, session_open=False, last_session_t=0, timeout=T) == "on"
    assert decide(now=1000, last_input_t=0, session_open=False, last_session_t=1000 - T + 1, timeout=T) == "on"
    assert decide(now=1000, last_input_t=1000 - T, session_open=False, last_session_t=1000 - T, timeout=T) == "off"


def test_an_open_session_keeps_the_screen_on_however_long_nobody_touches_the_mouse():
    assert decide(now=10 * T, last_input_t=0, session_open=True, last_session_t=0, timeout=T) == "on"


def test_input_wakes_the_screen_at_once():
    assert decide(now=5000, last_input_t=5000, session_open=False, last_session_t=0, timeout=T) == "on"


def test_a_session_that_just_ended_keeps_the_screen_on_for_the_timeout():
    assert decide(now=1000, last_input_t=0, session_open=False, last_session_t=999, timeout=T) == "on"
    assert decide(now=999 + T, last_input_t=0, session_open=False, last_session_t=999, timeout=T) == "off"


def test_a_zero_timeout_means_never_sleep():
    assert decide(now=1e9, last_input_t=0, session_open=False, last_session_t=0, timeout=0) == "on"


# --- core's address and /healthz -------------------------------------------------------------------------------

TOKEN = "f00d" * 16


@pytest.mark.parametrize(
    "url, origin",
    [
        (f"http://192.0.2.10:8090/#token={TOKEN}", "http://192.0.2.10:8090"),
        (f"https://box.example:8443/dash/?x=1#token={TOKEN}", "https://box.example:8443"),
        ("http://user:secret@box.example/", "http://box.example"),
        ("http://[2001:db8::1]:8090/#token=x", "http://[2001:db8::1]:8090"),
        ("file:///opt/gym-app/kiosk/index.html", None),
        ("javascript:alert(1)", None),
        ("", None),
        ("http://box.example:notaport/", None),
    ],
)
def test_only_the_origin_of_the_kiosk_url_is_kept(url, origin):
    assert core_origin(url) == origin


def test_core_is_found_at_the_box_address_from_server_env():
    """server.env (root's, from provision.sh --server-ip) holds the box's address and no secret; kiosk.env, with the
    token, is never read."""
    assert display.core_url({"GYM_SERVER_IP": "192.0.2.10"}) == "http://192.0.2.10:8090"
    assert display.core_url({"GYM_SERVER_IP": "2001:db8::1"}) == "http://[2001:db8::1]:8090"
    assert display.core_url({"GYM_SERVER_IP": ""}) is None
    assert display.core_url({}) is None
    assert display.core_url({"GYM_SERVER_IP": "not an address/x"}) is None


def test_gym_core_url_overrides_and_is_cut_to_its_origin():
    env = {"GYM_SERVER_IP": "192.0.2.10", "GYM_CORE_URL": f"http://192.0.2.20:8091/#token={TOKEN}"}
    assert display.core_url(env) == "http://192.0.2.20:8091"


def test_the_service_never_reads_kiosk_env():
    assert "kiosk.env" not in (PI / "gymcapture" / "display.py").read_text()
    assert "kiosk.env" not in (PI / "files" / "gym-display.service").read_text()


@pytest.mark.parametrize(
    "body, status",
    [
        (b'{"ok":true,"version":"1","db":true,"vision":true,"state":"idle"}', "idle"),
        (b'{"ok":true,"state":"watching"}', "open"),
        (b'{"ok":true,"state":"active"}', "open"),
        (b'{"ok":true,"state":"set"}', "open"),
        (b'{"ok":true,"state":"some-future-state"}', "open"),  # anything but idle is a session: never sleep in one
        (b'{"ok":true}', "unknown"),
        (b'{"state":null}', "unknown"),
        (b'["idle"]', "unknown"),
        (b"not json", "unknown"),
        (b"\xff\xfe", "unknown"),
        (b"", "unknown"),
    ],
)
def test_health_parsing(body, status):
    assert parse_health(body) == status


class FakeResponse:
    def __init__(self, body):
        self.body = body

    def read(self, n=-1):
        return self.body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def test_health_is_fetched_from_the_origin_with_a_timeout():
    calls = []

    def urlopen(url, timeout):
        calls.append((url, timeout))
        return FakeResponse(b'{"state":"set"}')

    assert fetch_health("http://192.0.2.10:8090", 2.0, urlopen=urlopen) == "open"
    assert calls == [("http://192.0.2.10:8090/healthz", 2.0)]


@pytest.mark.parametrize("error", [OSError("unreachable"), TimeoutError(), ValueError("bad"), RuntimeError("odd")])
def test_core_unreachable_is_unknown(error):
    def urlopen(url, timeout):
        raise error

    assert fetch_health("http://192.0.2.10:8090", 2.0, urlopen=urlopen) == "unknown"


def test_no_core_url_is_unknown_without_a_request():
    def urlopen(url, timeout):
        raise AssertionError("no request without a URL")

    assert fetch_health(None, 2.0, urlopen=urlopen) == "unknown"


def test_the_poller_logs_changes_once_and_never_the_url(caplog):
    answers = iter(["unknown", "unknown", "idle", "open", "open", "idle"])
    poller = HealthPoller("http://192.0.2.10:8090", fetch=lambda origin, timeout: next(answers))
    assert poller.status == "unknown"
    with caplog.at_level(logging.INFO, logger="gymcapture.display"):
        seen = []
        for _ in range(6):
            poller.poll_once()
            seen.append(poller.status)
    assert seen == ["unknown", "unknown", "idle", "open", "open", "idle"]
    messages = [r.getMessage() for r in caplog.records]
    assert len(messages) == 4, messages  # unreachable, idle, open, idle
    assert not any("192.0.2.10" in m for m in messages)


def test_the_poller_thread_polls_until_stopped():
    calls = []
    poller = HealthPoller("http://192.0.2.10:8090", interval=0.01, fetch=lambda o, t: calls.append(o) or "open")
    poller.start()
    try:
        for _ in range(200):
            if len(calls) >= 3:
                break
            display.time.sleep(0.01)
    finally:
        poller.stop()
    assert len(calls) >= 3 and poller.status == "open"


# --- input devices ---------------------------------------------------------------------------------------------


def _hexwords(value: int) -> str:
    """The way sysfs prints a capability bitmap: 64-bit words, most significant first, no padding."""
    words = []
    while True:
        words.append(f"{value & (2**64 - 1):x}")
        value >>= 64
        if not value:
            break
    return " ".join(reversed(words))


def _bits(*numbers: int) -> int:
    return sum(1 << n for n in numbers)


KEYBOARD_KEYS = _bits(*range(1, 32), 57)
MOUSE_REL = _bits(0, 1, 8)  # REL_X, REL_Y, REL_WHEEL
MOUSE_KEYS = _bits(0x110, 0x111, 0x112)  # BTN_LEFT, BTN_RIGHT, BTN_MIDDLE
TOUCH_ABS = _bits(0, 1)
TOUCH_KEYS = _bits(0x14A)  # BTN_TOUCH
CEC_KEYS = _bits(28, 103, 105, 106, 108, 1, 0x160)  # the HDMI CEC remote: a few keys, not a keyboard


def _sysdev(sys_dir: Path, name: str, label: str, key=0, rel=0, abs_=0, bustype="0003") -> None:
    """/sys/class/input/<name>: capability bitmaps (ints, or sysfs text as is) and the bus (0003 = USB)."""
    caps = sys_dir / name / "device" / "capabilities"
    caps.mkdir(parents=True)
    (sys_dir / name / "device" / "name").write_text(label + "\n")
    for cap, value in (("key", key), ("rel", rel), ("abs", abs_)):
        (caps / cap).write_text((value if isinstance(value, str) else _hexwords(value)) + "\n")
    if bustype is not None:
        (sys_dir / name / "device" / "id").mkdir()
        (sys_dir / name / "device" / "id" / "bustype").write_text(bustype + "\n")


# The Pi 4's HDMI CEC inputs as the real Pi shows them (/proc/bus/input/devices: EV=100017, Handlers=kbd): the CEC
# remote keymap, and REL_X/REL_Y that rc-core gives every remote for mouse emulation, so by capabilities alone they
# look like a pointer.
CEC_REAL_KEY = (
    "ffffc000000000 3ff 0 400000320fc200 40830c900000000 0 210300 49d2c040ec00 1e378000000000 8010000010000000"
)


@pytest.mark.parametrize("label", ["vc4-hdmi-0", "vc4-hdmi-1"])
def test_the_real_hdmi_cec_inputs_are_not_watched(tmp_path, label):
    _sysdev(tmp_path, "event0", label, key=CEC_REAL_KEY, rel=0b11, bustype="001e")  # BUS_CEC
    assert not is_pointer_or_keyboard(tmp_path / "event0")


def test_cec_is_recognised_by_its_bus_and_by_its_name_as_a_fallback(tmp_path):
    _sysdev(tmp_path, "event0", "some remote", key=KEYBOARD_KEYS, rel=MOUSE_REL, bustype="001e")
    _sysdev(tmp_path, "event1", "vc4-hdmi-0", key=CEC_REAL_KEY, rel=0b11, bustype=None)  # no id/bustype
    _sysdev(tmp_path, "event2", "Logitech USB Receiver", key=MOUSE_KEYS, rel=MOUSE_REL, bustype="0003")
    _sysdev(tmp_path, "event3", "BT keyboard", key=KEYBOARD_KEYS, bustype="0005")
    assert [is_pointer_or_keyboard(tmp_path / f"event{i}") for i in range(4)] == [False, False, True, True]


def test_bitmaps_parse_the_sysfs_way():
    assert parse_bitmap("0\n") == 0
    assert parse_bitmap("1 0\n") == 1 << 64
    assert parse_bitmap(_hexwords(KEYBOARD_KEYS)) == KEYBOARD_KEYS
    assert parse_bitmap("") == 0
    assert parse_bitmap("zz") == 0


def test_keyboards_mice_and_touchscreens_count_other_devices_do_not(tmp_path):
    _sysdev(tmp_path, "event0", "keyboard", key=KEYBOARD_KEYS)
    _sysdev(tmp_path, "event1", "mouse", key=MOUSE_KEYS, rel=MOUSE_REL)
    _sysdev(tmp_path, "event2", "touch", key=TOUCH_KEYS, abs_=TOUCH_ABS)
    _sysdev(tmp_path, "event3", "vc4-hdmi", key=CEC_KEYS)
    _sysdev(tmp_path, "event4", "accelerometer", abs_=_bits(0, 1, 2))
    assert [is_pointer_or_keyboard(tmp_path / f"event{i}") for i in range(5)] == [True, True, True, False, False]
    assert not is_pointer_or_keyboard(tmp_path / "event9")  # no sysfs entry


EV_SYN, EV_KEY, EV_REL, EV_ABS, EV_MSC, EV_LED = 0, 1, 2, 3, 4, 0x11


def _event(type_: int, code: int = 0, value: int = 1) -> bytes:
    """struct input_event on a 64-bit kernel: struct timeval (two longs), u16 type, u16 code, s32 value: 24 bytes."""
    return struct.pack("qqHHi", 1, 2, type_, code, value)


class Devices:
    """A fake /dev/input: each event device is a pipe; the test writes events into its write end."""

    def __init__(self, tmp_path: Path):
        self.dev = tmp_path / "dev"
        self.sys = tmp_path / "sys"
        self.dev.mkdir()
        self.sys.mkdir()
        self.writers: dict[str, int] = {}
        self.readers: dict[str, int] = {}
        self.opened: list[str] = []

    def add(self, name: str, **caps) -> None:
        (self.dev / name).touch()
        _sysdev(self.sys, name, name, **caps)

    def remove(self, name: str) -> None:
        (self.dev / name).unlink()

    def open(self, path: str) -> int:
        name = Path(path).name
        r, w = os.pipe()
        os.set_blocking(r, False)
        self.readers[name], self.writers[name] = r, w
        self.opened.append(name)
        return r

    def event(self, name: str, n: int = 1, type_: int = EV_REL) -> None:
        os.write(self.writers[name], _event(type_) * n)

    def raw(self, name: str, data: bytes) -> None:
        os.write(self.writers[name], data)

    def close(self) -> None:
        for fd in self.writers.values():
            try:
                os.close(fd)
            except OSError:
                pass


@pytest.fixture
def devices(tmp_path):
    d = Devices(tmp_path)
    yield d
    d.close()


def _watcher(devices, **kw):
    return InputWatcher(dev_dir=devices.dev, sys_dir=devices.sys, opener=devices.open, **kw)


def test_only_pointers_and_keyboards_are_opened(devices):
    devices.add("event0", key=KEYBOARD_KEYS)
    devices.add("event1", key=MOUSE_KEYS, rel=MOUSE_REL)
    devices.add("event2", key=CEC_KEYS)
    (devices.dev / "mouse0").touch()  # the legacy mousedev nodes are not event devices
    w = _watcher(devices)
    w.rescan()
    assert sorted(devices.opened) == ["event0", "event1"]
    w.close()


def test_any_event_is_activity_and_is_drained(devices):
    devices.add("event0", key=MOUSE_KEYS, rel=MOUSE_REL)
    w = _watcher(devices)
    w.rescan()
    assert w.wait(0) is False
    devices.event("event0", n=500)  # more than one read's worth
    assert w.wait(1.0) is True
    assert w.wait(0) is False  # drained: the same events do not count twice
    w.close()


def test_wait_with_no_devices_just_waits(devices):
    w = _watcher(devices)
    w.rescan()
    assert w.wait(0.01) is False


def test_a_device_that_vanishes_is_dropped_without_crashing(devices):
    devices.add("event0", key=KEYBOARD_KEYS)
    devices.add("event1", key=MOUSE_KEYS, rel=MOUSE_REL)
    reads = []

    def read(fd, n):
        if fd == devices.readers["event0"]:
            raise OSError(errno.ENODEV, "No such device")
        reads.append(fd)
        return os.read(fd, n)

    w = _watcher(devices, reader=read)
    w.rescan()
    devices.event("event0")
    devices.event("event1")
    assert w.wait(1.0) is True  # the mouse's event still counts
    assert sorted(w.devices) == [str(devices.dev / "event1")]
    w.close()


def test_eof_drops_the_device(devices):
    devices.add("event0", key=KEYBOARD_KEYS)
    w = _watcher(devices)
    w.rescan()
    os.close(devices.writers["event0"])
    assert w.wait(1.0) is False
    assert w.devices == {}


def test_rescans_pick_up_new_devices_and_forget_removed_ones(devices):
    clock = [0.0]
    devices.add("event0", key=KEYBOARD_KEYS)
    w = _watcher(devices, clock=lambda: clock[0], rescan_s=10)
    w.wait(0)  # the first wait scans
    assert devices.opened == ["event0"]
    devices.add("event1", key=MOUSE_KEYS, rel=MOUSE_REL)
    devices.remove("event0")
    clock[0] = 5.0
    w.wait(0)
    assert devices.opened == ["event0"]  # not yet
    clock[0] = 10.0
    w.wait(0)
    assert devices.opened == ["event0", "event1"]
    assert sorted(w.devices) == [str(devices.dev / "event1")]
    devices.event("event1")
    assert w.wait(1.0) is True
    w.close()


def test_a_device_that_cannot_be_opened_is_skipped_and_tried_again(devices, caplog):
    devices.add("event0", key=KEYBOARD_KEYS)
    fail = [True]

    def opener(path):
        if fail[0]:
            raise PermissionError(errno.EACCES, "Permission denied")
        return devices.open(path)

    w = InputWatcher(dev_dir=devices.dev, sys_dir=devices.sys, opener=opener)
    with caplog.at_level(logging.WARNING, logger="gymcapture.display"):
        w.rescan()
        w.rescan()
    assert w.devices == {}
    assert sum("input" in r.getMessage() for r in caplog.records) == 1  # said once (the input group?), not per scan
    fail[0] = False
    w.rescan()
    assert list(w.devices) == [str(devices.dev / "event0")]
    w.close()


def test_only_key_motion_and_absolute_events_are_activity(devices):
    """A keyboard's LED changes (EV_LED), scan codes (EV_MSC) and sync reports (EV_SYN) alone are not someone there."""
    devices.add("event0", key=KEYBOARD_KEYS)
    w = _watcher(devices)
    w.rescan()
    devices.raw("event0", _event(EV_SYN) + _event(EV_MSC) + _event(EV_LED))
    assert w.wait(1.0) is False
    for type_ in (EV_KEY, EV_REL, EV_ABS):
        devices.event("event0", type_=type_)
        assert w.wait(1.0) is True, type_
    w.close()


def test_an_event_split_across_reads_counts_once_it_is_whole(devices):
    devices.add("event0", key=KEYBOARD_KEYS)
    w = _watcher(devices)
    w.rescan()
    event = _event(EV_KEY, 30, 1)
    devices.raw("event0", event[:10])
    assert w.wait(1.0) is False
    devices.raw("event0", event[10:] + _event(EV_SYN)[:5])
    assert w.wait(1.0) is True
    devices.raw("event0", _event(EV_SYN)[5:])
    assert w.wait(1.0) is False  # the rest of the SYN: nothing


def test_a_select_error_sleeps_instead_of_spinning(devices):
    devices.add("event0", key=KEYBOARD_KEYS)
    slept = []
    w = _watcher(devices, sleep=slept.append)
    w.rescan()

    def broken(timeout=None):
        raise OSError(errno.EBADF, "Bad file descriptor")

    w._selector.select = broken
    assert w.wait(0.5) is False
    assert slept == [0.5]
    w.close()


def test_a_device_dropped_for_an_error_backs_off_and_is_logged_once(devices, caplog):
    clock = [0.0]
    devices.add("event0", key=KEYBOARD_KEYS)

    def read(fd, n):
        raise OSError(errno.EIO, "Input/output error")

    w = _watcher(devices, reader=read, clock=lambda: clock[0], rescan_s=1, error_backoff_s=300)
    with caplog.at_level(logging.INFO, logger="gymcapture.display"):
        w.wait(0)
        devices.event("event0")
        w.wait(1.0)
        assert w.devices == {}
        logged = len(caplog.records)
        for t in (10.0, 100.0, 299.0):
            clock[0] = t
            w.wait(0)
        assert devices.opened == ["event0"]  # not reopened within the backoff
        clock[0] = 300.0
        w.wait(0)
        assert devices.opened == ["event0", "event0"]
        devices.event("event0")
        w.wait(1.0)
        assert w.devices == {}
    assert logged == 2  # watching, dropped
    assert len(caplog.records) == logged  # the retry's open and drop are not logged again


def test_undecodable_sysfs_text_does_not_crash(devices):
    devices.add("event0", key=MOUSE_KEYS, rel=MOUSE_REL)
    (devices.sys / "event0" / "device" / "name").write_bytes(b"Mouse \xff\xfe\n")
    devices.add("event1", key=KEYBOARD_KEYS)
    (devices.sys / "event1" / "device" / "capabilities" / "key").write_bytes(b"\xff\xfe\n")
    w = _watcher(devices)
    w.rescan()
    assert list(w.devices) == [str(devices.dev / "event0")]
    w.close()


# --- the outputs, through wlr-randr -----------------------------------------------------------------------------

LISTING = """HDMI-A-1 "BNQ BenQ EW2440L 12345 (HDMI-A-1)"
  Make: BNQ
  Model: BenQ EW2440L
  Enabled: yes
  Modes:
    1920x1080 px, 60.000000 Hz (preferred, current)
HDMI-A-2 "Unknown (HDMI-A-2)"
  Enabled: no
"""


def test_outputs_are_the_unindented_lines_with_their_enabled_state():
    assert parse_outputs(LISTING) == [("HDMI-A-1", True), ("HDMI-A-2", False)]
    assert parse_outputs('HDMI-A-1 "x"\n  Modes:\n') == [("HDMI-A-1", None)]  # no Enabled line: unknown
    assert parse_outputs("") == []


class FakeRandr:
    """wlr-randr against a fake cage whose outputs are on (True) or off (False)."""

    def __init__(self, outputs=None):
        self.outputs = dict({"HDMI-A-1": True, "HDMI-A-2": True} if outputs is None else outputs)
        self.calls: list[list[str]] = []
        self.fail = False  # every call fails
        self.fail_set = False  # listing works, switching fails

    def listing(self) -> str:
        return "".join(
            f'{name} "Some Monitor ({name})"\n  Enabled: {"yes" if on else "no"}\n  Modes:\n'
            f"    1920x1080 px, 60.000000 Hz (preferred, current)\n"
            for name, on in self.outputs.items()
        )

    def __call__(self, args):
        self.calls.append(list(args))
        if self.fail or (args and self.fail_set):
            return SimpleNamespace(returncode=1, stdout="", stderr="failed to connect to display")
        if not args:
            return SimpleNamespace(returncode=0, stdout=self.listing(), stderr="")
        assert args[0] == "--output" and args[2] in ("--on", "--off")
        self.outputs[args[1]] = args[2] == "--on"
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    def sets(self):
        return [c for c in self.calls if c]


def _screen(randr, clock):
    return Screen(runner=randr, clock=lambda: clock[0], retry_s=5)


def test_every_listed_output_is_switched():
    randr, clock = FakeRandr(), [0.0]
    screen = _screen(randr, clock)
    screen.apply("off", "idle")
    assert randr.calls == [[], ["--output", "HDMI-A-1", "--off"], ["--output", "HDMI-A-2", "--off"]]
    assert screen.state == "off" and randr.outputs == {"HDMI-A-1": False, "HDMI-A-2": False}
    screen.apply("on", "input")
    assert randr.outputs == {"HDMI-A-1": True, "HDMI-A-2": True}


def test_outputs_already_in_the_wanted_state_are_left_alone():
    """No needless modeset (a flicker) when the service starts with the screen already on."""
    randr, clock = FakeRandr({"HDMI-A-1": True, "HDMI-A-2": False}), [0.0]
    screen = _screen(randr, clock)
    screen.apply("on", "start")
    assert randr.calls == [[], ["--output", "HDMI-A-2", "--on"]]
    randr.outputs["HDMI-A-2"] = False
    screen.apply("off", "idle")
    assert randr.sets()[-1] == ["--output", "HDMI-A-1", "--off"] and len(randr.sets()) == 2


def test_wlr_randr_runs_only_on_a_change(caplog):
    randr, clock = FakeRandr(), [0.0]
    screen = _screen(randr, clock)
    with caplog.at_level(logging.INFO, logger="gymcapture.display"):
        for want in ["on", "on", "off", "off", "off", "on", "on"]:
            screen.apply(want, "why")
    assert len(randr.calls) == 1 + 3 + 3  # three listings; both outputs switched twice
    assert [c[-1] for c in randr.sets()] == ["--off"] * 2 + ["--on"] * 2
    assert len([r for r in caplog.records if r.levelno == logging.INFO]) == 3  # each transition once


def test_a_failed_call_is_retried_later_and_on_is_reasserted(caplog):
    randr, clock = FakeRandr(), [0.0]
    screen = _screen(randr, clock)
    screen.apply("on", "start")
    randr.fail_set = True
    with caplog.at_level(logging.WARNING, logger="gymcapture.display"):
        screen.apply("off", "idle")
        assert screen.state is None  # unknown: it may be off or on
        n = len(randr.calls)
        clock[0] = 1.0
        screen.apply("off", "idle")
        assert len(randr.calls) == n  # not before retry_s
        clock[0] = 2.0
        randr.outputs["HDMI-A-1"] = False  # say the off half worked
        screen.apply("on", "input")  # a different wish is tried at once, even after a failure
        assert len(randr.calls) > n
    assert len(caplog.records) == 1  # one warning per run of failures
    randr.fail_set = False
    clock[0] = 3.0
    screen.apply("on", "input")  # still within retry_s of the failed "on"
    assert screen.state is None
    clock[0] = 7.0
    screen.apply("on", "input")
    assert screen.state == "on" and randr.outputs == {"HDMI-A-1": True, "HDMI-A-2": True}


def test_no_outputs_listed_is_a_failure():
    randr, clock = FakeRandr(outputs={}), [0.0]
    screen = _screen(randr, clock)
    screen.apply("off", "idle")
    assert screen.state is None and randr.sets() == []


@pytest.mark.parametrize("error", [FileNotFoundError("wlr-randr"), subprocess.TimeoutExpired("wlr-randr", 10)])
def test_a_runner_that_raises_is_a_failure_not_a_crash(error):
    def runner(args):
        raise error

    screen = Screen(runner=runner, clock=lambda: 0.0)
    screen.apply("off", "idle")
    assert screen.state is None


def test_the_wayland_environment_is_derived_from_the_users_runtime_dir():
    with tempfile.TemporaryDirectory() as runtime:  # short: a unix socket's path has a length limit
        socks = []
        for name in ("wayland-1", "wayland-0"):
            s = socket.socket(socket.AF_UNIX)
            s.bind(os.path.join(runtime, name))
            socks.append(s)
        Path(runtime, "wayland-0.lock").touch()
        Path(runtime, "wayland-00x").touch()
        try:
            env = wayland_env({"PATH": "/usr/bin", "XDG_RUNTIME_DIR": runtime}, uid=1000)
            assert env["XDG_RUNTIME_DIR"] == runtime and env["WAYLAND_DISPLAY"] == "wayland-0"
            assert env["PATH"] == "/usr/bin"
        finally:
            for s in socks:
                s.close()


def test_a_regular_file_is_not_a_wayland_socket(tmp_path):
    (tmp_path / "1000").mkdir()
    (tmp_path / "1000" / "wayland-0").touch()
    env = wayland_env({}, uid=1000, runtime_root=str(tmp_path))
    assert env["WAYLAND_DISPLAY"] == "wayland-0"  # the fallback name; wlr-randr then fails and is retried


def test_the_runtime_dir_defaults_to_run_user_uid(tmp_path):
    env = wayland_env({}, uid=1234, runtime_root=str(tmp_path))
    assert env["XDG_RUNTIME_DIR"] == str(tmp_path / "1234") and env["WAYLAND_DISPLAY"] == "wayland-0"


def test_set_wayland_variables_win():
    env = wayland_env({"XDG_RUNTIME_DIR": "/run/user/7", "WAYLAND_DISPLAY": "wayland-3"}, uid=1)
    assert env["XDG_RUNTIME_DIR"] == "/run/user/7" and env["WAYLAND_DISPLAY"] == "wayland-3"


def test_the_exit_on_is_tried_even_right_after_a_failed_on():
    randr, clock = FakeRandr({"HDMI-A-1": False}), [0.0]
    screen = _screen(randr, clock)
    randr.fail = True
    screen.apply("on", "start")
    randr.fail = False
    clock[0] = 1.0
    screen.apply("on", "stopping")
    assert screen.state is None  # backing off
    screen.apply("on", "stopping", force=True)
    assert screen.state == "on" and randr.outputs == {"HDMI-A-1": True}


def test_the_state_is_reasserted_every_minute(caplog):
    """cage restarted, or a monitor plugged in while the screen was off: its output comes up on. A listing a minute
    puts it right; outputs already so are left alone."""
    randr, clock = FakeRandr(), [0.0]
    screen = Screen(runner=randr, clock=lambda: clock[0], retry_s=5, reassert_s=60)
    screen.apply("off", "idle")
    randr.outputs["HDMI-A-2"] = True  # it came back on by itself
    n = len(randr.calls)
    clock[0] = 59.0
    screen.apply("off", "idle")
    assert len(randr.calls) == n
    with caplog.at_level(logging.INFO, logger="gymcapture.display"):
        clock[0] = 60.0
        screen.apply("off", "idle")
    assert randr.calls[n:] == [[], ["--output", "HDMI-A-2", "--off"]]
    assert screen.state == "off" and len(caplog.records) == 1
    clock[0] = 120.0
    screen.apply("off", "idle")
    assert randr.calls[n + 2 :] == [[]]  # listing only: nothing to put right


def test_a_failed_reassert_is_retried():
    randr, clock = FakeRandr(), [0.0]
    screen = Screen(runner=randr, clock=lambda: clock[0], retry_s=5, reassert_s=60)
    screen.apply("on", "start")
    randr.fail = True
    clock[0] = 60.0
    screen.apply("on", "recent activity")
    assert screen.state is None
    randr.fail = False
    clock[0] = 65.0
    screen.apply("on", "recent activity")
    assert screen.state == "on"


@pytest.mark.parametrize(
    "error", [UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid start byte"), ValueError("odd"), KeyError("x")]
)
def test_any_error_from_the_runner_is_a_failure_not_a_crash(error):
    def runner(args):
        raise error

    screen = Screen(runner=runner, clock=lambda: 0.0)
    screen.apply("off", "idle")
    assert screen.state is None


FAKE_RANDR = """#!/bin/sh
d=$(dirname "$0")
printf '%s|%s|%s\\n' "$*" "$XDG_RUNTIME_DIR" "$WAYLAND_DISPLAY" >> "$d/calls"
[ -n "$RANDR_SLEEP" ] && sleep "$RANDR_SLEEP"
if [ $# -eq 0 ]; then
  printf 'HDMI-A-1 "Mon\\377\\376 (HDMI-A-1)"\\n  Enabled: %s\\n' "$(cat "$d/state")"
  exit 0
fi
case "$3" in --on) echo yes > "$d/state" ;; --off) echo no > "$d/state" ;; esac
"""


@pytest.fixture
def fake_randr(tmp_path, monkeypatch):
    """A wlr-randr on PATH with one output; it prints a non-UTF-8 description (EDID strings can be anything)."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    script = bin_dir / "wlr-randr"
    script.write_text(FAKE_RANDR)
    script.chmod(0o755)
    (bin_dir / "state").write_text("yes\n")
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    return bin_dir


def test_wlr_randr_output_that_is_not_utf8_does_not_crash(fake_randr):
    result = display.run_wlr_randr([])
    assert result.returncode == 0 and "\ufffd" in result.stdout
    screen = Screen()
    screen.apply("off", "idle")
    assert screen.state == "off" and (fake_randr / "state").read_text() == "no\n"


def test_wlr_randr_runs_in_the_cage_sessions_wayland_environment(fake_randr, monkeypatch):
    monkeypatch.delenv("XDG_RUNTIME_DIR", raising=False)
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    display.run_wlr_randr([])
    assert (fake_randr / "calls").read_text() == f"|/run/user/{os.getuid()}|wayland-0\n"


def test_wlr_randr_is_given_a_timeout(fake_randr, monkeypatch):
    monkeypatch.setenv("RANDR_SLEEP", "5")
    monkeypatch.setattr(display, "WLR_RANDR_TIMEOUT_S", 0.3)
    with pytest.raises(subprocess.TimeoutExpired):
        display.run_wlr_randr([])
    screen = Screen()
    started = time.monotonic()
    screen.apply("off", "idle")
    assert screen.state is None and time.monotonic() - started < 3


# --- the loop ---------------------------------------------------------------------------------------------------


class Scripted:
    """The loop's world, one entry per iteration: (seconds passed, input?, core's status)."""

    def __init__(self, steps):
        self.steps = list(steps)
        self.t = 0.0
        self.i = -1
        self.status = "unknown"

    def clock(self):
        return self.t

    def wait(self, timeout):
        self.i += 1
        dt, active, status = self.steps[self.i]
        self.t += dt
        self.status = status
        return active

    def stop(self):
        return self.i + 1 >= len(self.steps)


def _run(steps, idle_s=T):
    world = Scripted(steps)
    randr = FakeRandr()
    screen = Screen(runner=randr, clock=world.clock)
    states = []

    class Recorder:
        def apply(self, want, reason, force=False):
            screen.apply(want, reason, force=force)
            states.append(screen.state)

    run(SimpleNamespace(wait=world.wait), lambda: world.status, Recorder(), world.clock, idle_s, world.stop)
    assert states[-1] == "on"  # the loop turns the screen on as it stops
    return states[:-1], screen, randr


def test_the_loop_sleeps_after_the_timeout_and_wakes_on_input():
    steps = [(1, False, "idle")] * 3 + [(T, False, "idle")] + [(1, False, "idle")] * 2 + [(0.2, True, "idle")]
    states, screen, _ = _run(steps)
    assert states == ["on", "on", "on", "off", "off", "off", "on"]


def test_the_loop_never_sleeps_during_a_session():
    states, _, _ = _run([(1, False, "open")] + [(T, False, "open")] * 5)
    assert set(states) == {"on"}


def test_a_session_opened_elsewhere_wakes_the_screen():
    states, _, _ = _run([(T + 1, False, "idle"), (3, False, "open")])
    assert states == ["off", "on"]


def test_core_unreachable_from_the_start_counts_as_no_session():
    states, _, _ = _run([(1, False, "unknown"), (T, False, "unknown")])
    assert states == ["on", "off"]


def test_core_unreachable_keeps_the_last_answer_so_a_session_keeps_the_screen_on():
    """Session open, then core stops answering for 25 minutes (under the cap): the screen stays on. Only core's
    explicit idle ends the session; the screen sleeps one timeout after that."""
    away = [(60, False, "unknown")] * 25
    states, _, _ = _run([(1, False, "open")] + away + [(1, False, "idle"), (T - 2, False, "idle"), (2, False, "idle")])
    assert states == ["on"] * 26 + ["on", "on", "off"]


def test_a_session_is_over_once_core_has_been_away_for_half_an_hour(caplog):
    """The box off overnight mid-session must not keep the screen lit until morning: core would have ended the
    session after 20 idle minutes anyway. From then on the screen sleeps one idle timeout later."""
    cap = display.SESSION_UNREACHABLE_CAP_S
    assert cap == 1800
    steps = [(1, False, "open")] + [(60, False, "unknown")] * 29 + [(59, False, "unknown")]  # t = 1800
    steps += [(1, False, "unknown")]  # t = 1801: 1800 s since the last "open"
    steps += [(T - 1, False, "unknown"), (1, False, "unknown"), (5, False, "unknown")]  # t = 2400, 2401, 2406
    with caplog.at_level(logging.INFO, logger="gymcapture.display"):
        states, _, _ = _run(steps)
    assert states == ["on"] * 31 + ["on", "on", "off", "off"]  # over at t = 1801; dark from 1801 + T
    assert sum("half an hour" in r.getMessage() or "30 min" in r.getMessage() for r in caplog.records) == 1


def test_an_open_answer_after_the_cap_is_a_session_again():
    states, _, _ = _run([(1, False, "open"), (1800, False, "unknown"), (T, False, "unknown"), (1, False, "open")])
    assert states == ["on", "on", "off", "on"]


def test_a_session_that_ends_while_core_is_away_is_seen_once_core_answers_idle():
    states, _, _ = _run([(1, False, "open"), (T * 3, False, "unknown"), (1, False, "idle"), (T, False, "unknown")])
    assert states == ["on", "on", "on", "off"]


def test_the_screen_is_turned_on_when_the_loop_stops():
    states, screen, randr = _run([(T + 1, False, "idle")])
    assert states == ["off"]
    assert screen.state == "on" and randr.sets()[-1][-1] == "--on"


def test_the_service_runs_as_the_kiosk_user_with_the_input_group():
    unit = (PI / "files" / "gym-display.service").read_text()
    for line in [
        "User=@USER@",
        "SupplementaryGroups=input",
        "PartOf=gym-kiosk.service",
        "After=gym-kiosk.service",
        "Restart=on-failure",
        "WantedBy=gym-kiosk.service",
        "EnvironmentFile=-/etc/gym-app/server.env",
        "EnvironmentFile=-/etc/gym-app/display.env",
        "ExecStart=/usr/bin/python3 -m gymcapture.display\n",
    ]:
        assert line in unit, line
    assert "ExecStartPre" not in unit and "RuntimeDirectory" not in unit  # no root step, nothing to write
    assert unit.index("server.env") < unit.index("display.env")  # display.env's GYM_CORE_URL wins
    example = (PI / "files" / "display.env.example").read_text()
    assert "GYM_DISPLAY_IDLE_S=600" in example


def test_a_lasting_fault_backs_off_and_kiosk_restarts_never_fail_the_service():
    """Restarts back off from 5 s to 5 min instead of hammering; there is no start limit, because every kiosk restart
    restarts this service too (PartOf=) and five of them in a few minutes would leave it failed."""
    unit = (PI / "files" / "gym-display.service").read_text()
    head, service = unit.split("[Service]")
    assert "StartLimitIntervalSec=0" in head and "StartLimitBurst" not in unit
    for line in ["Restart=on-failure", "RestartSec=5", "RestartSteps=", "RestartMaxDelaySec=300"]:
        assert line in service, line


def test_the_service_is_hardened_without_losing_input_or_the_wayland_socket():
    unit = (PI / "files" / "gym-display.service").read_text()
    for line in [
        "NoNewPrivileges=yes",
        "ProtectSystem=strict",
        "PrivateTmp=yes",
        "RestrictAddressFamilies=AF_UNIX AF_INET AF_INET6",
        "ProtectKernelTunables=yes",
        "ProtectKernelModules=yes",
        "ProtectControlGroups=yes",
    ]:
        assert line in unit, line
    for breaks in ["PrivateDevices", "ProtectHome", "PrivateUsers"]:  # /dev/input, /run/user, the input group
        assert not re.search(rf"^{breaks}=", unit, re.M), breaks


def test_the_idle_setting_is_read_from_the_environment():
    assert display.idle_seconds({"GYM_DISPLAY_IDLE_S": "300"}) == 300
    assert display.idle_seconds({}) == 600
    assert display.idle_seconds({"GYM_DISPLAY_IDLE_S": "0"}) == 0
    assert display.idle_seconds({"GYM_DISPLAY_IDLE_S": "ten"}) == 600
    assert display.idle_seconds({"GYM_DISPLAY_IDLE_S": "-5"}) == 600


def test_the_loop_forces_the_exit_on():
    calls = []
    screen = SimpleNamespace(apply=lambda want, reason, force=False: calls.append((want, force)))
    world = Scripted([(T + 1, False, "idle")])
    run(SimpleNamespace(wait=world.wait), lambda: world.status, screen, world.clock, T, world.stop)
    assert calls == [("off", False), ("on", True)]


class FakeCore:
    """core's /healthz on 127.0.0.1, answering with `state`."""

    def __init__(self):
        self.state = "idle"
        core = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                body = f'{{"ok":true,"state":"{core.state}"}}'.encode()
                self.send_response(200 if self.path == "/healthz" else 404)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def _until(predicate, timeout=10.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if predicate():
            return True
        time.sleep(0.05)
    return False


def test_main_follows_core_and_turns_the_screen_on_at_sigterm(tmp_path, fake_randr):
    """The real entry point: the poller's answers reach the loop, the screen sleeps and wakes with core's state, and
    SIGTERM ends the service cleanly with the screen on."""
    core = FakeCore()
    (tmp_path / "input").mkdir()
    state = fake_randr / "state"
    env = {
        "PATH": os.environ["PATH"],
        "GYM_CORE_URL": f"{core.url}/#token={TOKEN}",
        "GYM_DISPLAY_IDLE_S": "0.5",
        "XDG_RUNTIME_DIR": str(tmp_path),
        "WAYLAND_DISPLAY": "wayland-0",
    }
    log_path = tmp_path / "log"
    with open(log_path, "w") as log_file:
        proc = subprocess.Popen(
            [sys.executable, "-m", "gymcapture.display", "--dev-dir", str(tmp_path / "input"), "--poll-s", "0.1"],
            cwd=PI,
            env=env,
            stdout=log_file,
            stderr=subprocess.STDOUT,
        )
    try:
        assert _until(lambda: state.read_text() == "no\n"), log_path.read_text()
        core.state = "set"
        assert _until(lambda: state.read_text() == "yes\n"), log_path.read_text()
        core.state = "idle"
        assert _until(lambda: state.read_text() == "no\n"), log_path.read_text()
        proc.send_signal(signal.SIGTERM)
        assert proc.wait(timeout=10) == 0
    finally:
        if proc.poll() is None:
            proc.kill()
        core.close()
    assert state.read_text() == "yes\n"
    log = log_path.read_text()
    assert "display off" in log and "display on" in log and "a workout session is open" in log
    assert TOKEN not in log
