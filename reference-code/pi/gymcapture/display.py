"""The wall display sleeps while the gym is idle: `python3 -m gymcapture.display` (gym-display.service, pi/README.md).

The HDMI output goes off once BOTH no workout session has been open (core's /healthz `state`) AND there has been no
mouse or keyboard input for the idle timeout (GYM_DISPLAY_IDLE_S, default 600 s; 0 = never). It comes back on at
once on any input, or when a session opens (started from the watch or by voice). Standard library only: it runs on
the Pi's system Python.

- Input: every /dev/input/event* device that is a pointer or a keyboard (by its sysfs capabilities), watched with a
  selector; a key, motion or absolute event (EV_KEY, EV_REL, EV_ABS) is activity, LED, scan-code and sync reports are
  not. Devices are rescanned every 10 s for hotplug; one that fails is retried after a backoff.
- Session: core's /healthz every 3 s, in a thread, so a slow or down box never delays waking on input. Every state
  but "idle" (core's "watching", "active", "set") means a session is open. When core does not answer, the last
  answer stands: only core's own "idle" ends a session, so a session never goes dark because the box is away. No
  answer yet counts as no session.
- Output: cage 0.3.1 has wlr-output-management (not output power management), so `wlr-randr --output NAME --off`
  / `--on` for every output `wlr-randr` lists (either micro-HDMI port) that is not already so, run in the cage
  session's Wayland environment. On a change, and re-asserted every minute (cage restarted, a monitor plugged in);
  a failed switch (cage not up yet) is retried, and "on" is tried at start and on exit.
- Core's address: http://GYM_SERVER_IP:8090, from /etc/gym-app/server.env (root's, written by provision.sh from
  --server-ip; no secret). GYM_CORE_URL overrides it, cut to scheme://host:port. The kiosk's URL file, which holds
  the API token, is never read.
"""

from __future__ import annotations

import argparse
import errno
import json
import logging
import os
import re
import selectors
import signal
import stat
import struct
import subprocess
import sys
import threading
import time
import urllib.request
from collections.abc import Callable
from pathlib import Path
from urllib.parse import urlsplit

log = logging.getLogger("gymcapture.display")

IDLE_S_DEFAULT = 600.0
CORE_PORT = 8090
POLL_S = 3.0  # core's /healthz
HEALTH_TIMEOUT_S = 2.0
RESCAN_S = 10.0  # input hotplug
ERROR_BACKOFF_S = 300.0  # an input device that failed is reopened no sooner than this
RETRY_S = 5.0  # a failed wlr-randr switch
REASSERT_S = 60.0  # the wanted state is checked (one listing) this often
WLR_RANDR_TIMEOUT_S = 10.0
# Core unreachable this long since its last "open" answer: the session is taken as over (the box off overnight must
# not keep the screen lit). Core ends a session after 20 idle minutes, and when it starts again it ends the sessions
# already past that timeout, so by now the session is gone anyway.
SESSION_UNREACHABLE_CAP_S = 1800.0
TICK_S = 1.0  # the loop's longest sleep: a session seen by the poller turns the screen on within this

# --- the decision ------------------------------------------------------------------------------------------------


def decide(now: float, last_input_t: float, session_open: bool, last_session_t: float, timeout: float) -> str:
    """'on' or 'off'. Off only when no session is open and both the last input and the last moment a session was
    seen open are at least `timeout` ago. timeout <= 0: never off."""
    if timeout <= 0 or session_open:
        return "on"
    if now - last_input_t < timeout or now - last_session_t < timeout:
        return "on"
    return "off"


def idle_seconds(environ) -> float:
    text = environ.get("GYM_DISPLAY_IDLE_S", "")
    if not text:
        return IDLE_S_DEFAULT
    try:
        value = float(text)
    except ValueError:
        value = -1.0
    if not value >= 0:  # also NaN
        log.warning("GYM_DISPLAY_IDLE_S=%r is not a number of seconds >= 0; using %g", text, IDLE_S_DEFAULT)
        return IDLE_S_DEFAULT
    return value


# --- core's address and /healthz ---------------------------------------------------------------------------------


def core_origin(url: str) -> str | None:
    """scheme://host[:port] of an http(s) URL: no user info, path, query or fragment. None for anything else."""
    try:
        parts = urlsplit(url.strip())
        port = parts.port
    except ValueError:
        return None
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return None
    host = f"[{parts.hostname}]" if ":" in parts.hostname else parts.hostname
    return f"{parts.scheme}://{host}" + (f":{port}" if port else "")


def core_url(environ) -> str | None:
    """GYM_CORE_URL's origin if set, else http://GYM_SERVER_IP:8090 (server.env), else None."""
    if environ.get("GYM_CORE_URL"):
        return core_origin(environ["GYM_CORE_URL"])
    ip = environ.get("GYM_SERVER_IP", "").strip()
    if not re.fullmatch(r"[A-Za-z0-9.:-]+", ip):  # an address (or a host name), nothing else
        return None
    return core_origin(f"http://[{ip}]:{CORE_PORT}" if ":" in ip else f"http://{ip}:{CORE_PORT}")


def parse_health(body: bytes) -> str:
    """'open' (a workout session is open: any state but idle), 'idle', or 'unknown' (not core's answer)."""
    try:
        data = json.loads(body)
    except ValueError:  # UnicodeDecodeError too
        return "unknown"
    state = data.get("state") if isinstance(data, dict) else None
    if not isinstance(state, str) or not state:
        return "unknown"
    return "idle" if state == "idle" else "open"


def fetch_health(origin: str | None, timeout: float, urlopen=urllib.request.urlopen) -> str:
    if not origin:
        return "unknown"
    try:
        with urlopen(f"{origin}/healthz", timeout=timeout) as response:
            return parse_health(response.read(65536))
    except Exception:  # unreachable, timed out, an HTTP error, anything: no answer
        return "unknown"


class HealthPoller:
    """Polls core in its own thread; `status` is the latest answer. Each change is logged once, without the URL."""

    MESSAGES = {
        "unknown": (logging.WARNING, "core: no answer from /healthz (or no core URL); keeping its last answer"),
        "idle": (logging.INFO, "core: no workout session"),
        "open": (logging.INFO, "core: a workout session is open"),
    }

    def __init__(
        self,
        origin: str | None,
        interval: float = POLL_S,
        timeout: float = HEALTH_TIMEOUT_S,
        fetch: Callable[[str | None, float], str] = fetch_health,
    ) -> None:
        self.origin, self.interval, self.timeout, self.fetch = origin, interval, timeout, fetch
        self.status = "unknown"
        self._logged: str | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def poll_once(self) -> None:
        status = self.fetch(self.origin, self.timeout)
        self.status = status
        if status != self._logged:
            self._logged = status
            log.log(*self.MESSAGES[status])

    def _loop(self) -> None:
        while not self._stop.is_set():
            self.poll_once()
            self._stop.wait(self.interval)

    def start(self) -> None:
        self._thread = threading.Thread(target=self._loop, name="healthz", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(self.timeout + 1)


# --- input devices -----------------------------------------------------------------------------------------------

WORD_BITS = 8 * struct.calcsize("L")  # sysfs prints capability bitmaps as unsigned longs
REL_XY = 0b11  # REL_X, REL_Y
ABS_XY = 0b11  # ABS_X, ABS_Y
KEYBOARD_ROW = 0xFFFFFFFE  # KEY_ESC .. KEY_S (1-31): udev's test for a keyboard
POINTER_BUTTONS = (0x110, 0x140, 0x145, 0x14A)  # BTN_LEFT, BTN_TOOL_PEN, BTN_TOOL_FINGER, BTN_TOUCH
# struct input_event: struct timeval (two longs), u16 type, u16 code, s32 value: 24 bytes on the 64-bit Pi OS
EVENT_SIZE = struct.calcsize("llHHi")
TYPE_OFFSET = struct.calcsize("ll")
ACTIVITY_TYPES = frozenset({1, 2, 3})  # EV_KEY, EV_REL, EV_ABS (not EV_SYN, EV_MSC, EV_LED, ...)


def parse_bitmap(text: str) -> int:
    value = 0
    try:
        for word in text.split():
            value = (value << WORD_BITS) | int(word, 16)
    except ValueError:
        return 0
    return value


def _read_text(path: Path) -> str:
    """A sysfs file's text, "" if it cannot be read; bytes that are not UTF-8 are replaced, never raised."""
    try:
        return path.read_text(errors="replace")
    except Exception:
        return ""


def _capability(sys_event: Path, name: str) -> int:
    return parse_bitmap(_read_text(sys_event / "device" / "capabilities" / name))


def is_pointer_or_keyboard(sys_event: Path) -> bool:
    """A mouse, touchpad, touchscreen or tablet, or a full keyboard, from /sys/class/input/eventN. Devices with a few
    keys (the HDMI CEC remote, power buttons, a mouse's "consumer control") and sensors are not: they could wake the
    screen by themselves."""
    if is_cec(sys_event):
        return False
    key = _capability(sys_event, "key")
    if key & KEYBOARD_ROW == KEYBOARD_ROW:
        return True
    if _capability(sys_event, "rel") & REL_XY == REL_XY:
        return True
    return _capability(sys_event, "abs") & ABS_XY == ABS_XY and any(key >> b & 1 for b in POINTER_BUTTONS)


BUS_CEC = 0x1E


def is_cec(sys_event: Path) -> bool:
    """An HDMI CEC input (the Pi's vc4-hdmi-0/-1): the TV remote's keymap plus rc-core's REL_X/REL_Y make it look like
    a keyboard and a pointer, and the monitor can send it events by itself. By its bus, else by the driver's name."""
    try:
        if int(_read_text(sys_event / "device" / "id" / "bustype").strip() or "-1", 16) == BUS_CEC:
            return True
    except ValueError:
        pass
    return _read_text(sys_event / "device" / "name").strip().startswith("vc4-hdmi")


def _open_device(path: str) -> int:
    return os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC)


def count_activity(data: bytes) -> bool:
    """Whether whole input_events in `data` include a key, motion or absolute event."""
    for start in range(0, len(data) - EVENT_SIZE + 1, EVENT_SIZE):
        (type_,) = struct.unpack_from("H", data, start + TYPE_OFFSET)
        if type_ in ACTIVITY_TYPES:
            return True
    return False


class InputWatcher:
    """Watches the pointer and keyboard event devices. wait(timeout) is True if any key, motion or absolute event
    arrived (everything is read and thrown away). Reading an evdev device does not take it from the compositor: cage
    and Chromium still get it. A device that fails (other than being unplugged) is left alone for error_backoff_s,
    and its later failures are not logged again until it has worked."""

    def __init__(
        self,
        dev_dir="/dev/input",
        sys_dir="/sys/class/input",
        opener=_open_device,
        reader=os.read,
        clock=time.monotonic,
        sleep=time.sleep,
        rescan_s: float = RESCAN_S,
        error_backoff_s: float = ERROR_BACKOFF_S,
    ) -> None:
        self.dev_dir, self.sys_dir = Path(dev_dir), Path(sys_dir)
        self.opener, self.reader, self.clock, self.sleep = opener, reader, clock, sleep
        self.rescan_s, self.error_backoff_s = rescan_s, error_backoff_s
        self.devices: dict[str, int] = {}  # path -> fd
        self._partial: dict[str, bytes] = {}  # path -> the start of an event a read split
        self._selector = selectors.DefaultSelector()
        self._next_scan = float("-inf")
        self._unopenable: set[str] = set()
        self._resting: dict[str, float] = {}  # path -> when it may be reopened, after an error
        self._quiet: set[str] = set()  # paths that failed: their open/drop lines are not logged again

    def rescan(self) -> None:
        try:
            names = sorted(p.name for p in self.dev_dir.iterdir() if re.fullmatch(r"event\d+", p.name))
        except OSError:
            names = []
        paths = {str(self.dev_dir / n): n for n in names}
        for path in [p for p in self.devices if p not in paths]:
            self._drop(path, "removed")
        now = self.clock()
        for path, name in paths.items():
            if path in self.devices or self._resting.get(path, now) > now:
                continue
            if not is_pointer_or_keyboard(self.sys_dir / name):
                continue
            try:
                fd = self.opener(path)
            except OSError as e:
                if path not in self._unopenable:
                    self._unopenable.add(path)
                    log.warning("cannot open %s (%s): is the service in the input group?", path, e.strerror or e)
                continue
            self._unopenable.discard(path)
            self._resting.pop(path, None)
            self.devices[path] = fd
            self._selector.register(fd, selectors.EVENT_READ, path)
            if path not in self._quiet:
                log.info("watching %s (%s)", path, _read_text(self.sys_dir / name / "device" / "name").strip() or "?")

    def _drop(self, path: str, why: str, failed: bool = False) -> None:
        fd = self.devices.pop(path)
        self._partial.pop(path, None)
        try:
            self._selector.unregister(fd)
        except (KeyError, ValueError, OSError):
            pass
        try:
            os.close(fd)
        except OSError:
            pass
        if failed:
            self._resting[path] = self.clock() + self.error_backoff_s
        if path not in self._quiet:
            log.info("input device %s %s", path, why)
        if failed:
            self._quiet.add(path)

    def wait(self, timeout: float) -> bool:
        if self.clock() >= self._next_scan:
            self._next_scan = self.clock() + self.rescan_s
            self.rescan()
        if not self.devices:
            self.sleep(timeout)
            return False
        try:
            ready = self._selector.select(timeout)
        except (OSError, ValueError) as e:  # never spin: wait out the tick, the next rescan sorts the devices out
            log.debug("select failed: %s", e)
            self.sleep(timeout)
            return False
        active = False
        for key, _ in ready:
            if key.data in self.devices:
                active |= self._drain(key.fd, key.data)
        return active

    def _drain(self, fd: int, path: str) -> bool:
        data = self._partial.pop(path, b"")
        while True:
            try:
                chunk = self.reader(fd, 4096)
            except BlockingIOError:
                break
            except OSError as e:
                gone = e.errno == errno.ENODEV
                self._drop(path, "gone" if gone else f"failed ({e.strerror or e})", failed=not gone)
                return count_activity(data)
            if not chunk:
                self._drop(path, "closed", failed=True)
                return count_activity(data)
            data += chunk
        whole = len(data) - len(data) % EVENT_SIZE
        if whole < len(data):
            self._partial[path] = data[whole:]
        active = count_activity(data[:whole])
        if active:
            self._quiet.discard(path)
        return active

    def close(self) -> None:
        for path in list(self.devices):
            fd = self.devices.pop(path)
            try:
                self._selector.unregister(fd)
            except (KeyError, ValueError, OSError):
                pass
            os.close(fd)
        self._selector.close()


# --- the outputs, through wlr-randr ------------------------------------------------------------------------------


def wayland_env(environ, uid: int, runtime_root: str = "/run/user") -> dict[str, str]:
    """`environ` plus the cage session's XDG_RUNTIME_DIR (/run/user/<uid>) and WAYLAND_DISPLAY (the lowest-numbered
    wayland-N socket there, else wayland-0), unless they are set."""
    env = dict(environ)
    runtime = env.get("XDG_RUNTIME_DIR") or f"{runtime_root}/{uid}"
    env["XDG_RUNTIME_DIR"] = runtime
    if not env.get("WAYLAND_DISPLAY"):
        sockets = []
        try:
            for entry in os.scandir(runtime):
                m = re.fullmatch(r"wayland-(\d+)", entry.name)
                if m and stat.S_ISSOCK(entry.stat().st_mode):
                    sockets.append((int(m.group(1)), entry.name))
        except OSError:
            pass
        env["WAYLAND_DISPLAY"] = min(sockets)[1] if sockets else "wayland-0"
    return env


def run_wlr_randr(args: list[str]) -> subprocess.CompletedProcess:
    """wlr-randr in the cage session. Its output names monitors from their EDID, which need not be UTF-8."""
    env = wayland_env(os.environ, os.getuid())
    return subprocess.run(
        ["wlr-randr", *args], env=env, capture_output=True, text=True, errors="replace", timeout=WLR_RANDR_TIMEOUT_S
    )


def parse_outputs(listing: str) -> list[tuple[str, bool | None]]:
    """(name, enabled) per output in `wlr-randr`'s listing: each output is an unindented line `NAME "description"`,
    followed by indented lines including `Enabled: yes|no` (None if there is none)."""
    outputs: list[tuple[str, bool | None]] = []
    for line in listing.splitlines():
        if not line.strip():
            continue
        if not line[0].isspace():
            outputs.append((line.split()[0], None))
        elif outputs and line.strip().startswith("Enabled:"):
            value = line.split(":", 1)[1].strip()
            outputs[-1] = (outputs[-1][0], {"yes": True, "no": False}.get(value))
    return outputs


class SwitchError(Exception):
    pass


class Screen:
    """Switches every output wlr-randr lists (those not already so) when the wanted state differs from the last one
    set, and checks it again every reassert_s (one listing; only outputs that differ are switched). After a failure
    the state is unknown (None), so either wish is tried again; the same wish no sooner than retry_s later, unless
    forced (the last "on" at exit)."""

    def __init__(
        self,
        runner: Callable[[list[str]], object] = run_wlr_randr,
        clock=time.monotonic,
        retry_s: float = RETRY_S,
        reassert_s: float = REASSERT_S,
    ) -> None:
        self.runner, self.clock, self.retry_s, self.reassert_s = runner, clock, retry_s, reassert_s
        self.state: str | None = None
        self._failed: tuple[str, float] | None = None  # (wish, when) of the last failure
        self._checked = float("-inf")  # when the state was last set or confirmed

    def apply(self, want: str, reason: str, force: bool = False) -> None:
        now = self.clock()
        if want == self.state:
            if now - self._checked < self.reassert_s:
                return
        elif not force and self._failed and self._failed[0] == want and now - self._failed[1] < self.retry_s:
            return
        try:
            switched = self._switch(want)
        except Exception as e:  # wlr-randr missing, failing, hanging, printing anything: never crash the service
            if self._failed is None:
                log.warning("display %s failed: %s; retrying (is cage running?)", want, e)
            self.state, self._failed = None, (want, now)
            return
        was = self.state
        self.state, self._failed, self._checked = want, None, now
        if was != want:
            log.info("display %s: %s", want, reason)
        elif switched:
            log.info(
                "display %s again: %s output(s) were not (cage restarted, or a monitor plugged in?)", want, switched
            )

    def _switch(self, want: str) -> int:
        """Switch the outputs not already `want`; how many were. Raises on any failure."""
        listing = self.runner([])
        if listing.returncode != 0:
            raise SwitchError(f"wlr-randr: {(listing.stderr or '').strip() or listing.returncode}")
        outputs = parse_outputs(listing.stdout or "")
        if not outputs:
            raise SwitchError("wlr-randr lists no outputs")
        switched = 0
        for name, enabled in outputs:
            if enabled == (want == "on"):
                continue  # already so: no needless modeset
            result = self.runner(["--output", name, f"--{want}"])
            if result.returncode != 0:
                raise SwitchError(f"wlr-randr --output {name} --{want}: {(result.stderr or '').strip()}")
            switched += 1
        return switched


# --- the loop ----------------------------------------------------------------------------------------------------


def run(
    watcher,
    session_status: Callable[[], str],
    screen,
    clock: Callable[[], float],
    idle_s: float,
    stop: Callable[[], bool],
    tick: float = TICK_S,
    session_cap_s: float = SESSION_UNREACHABLE_CAP_S,
) -> None:
    """Until stop(): wait for input (at most `tick`), then set the screen. Starting counts as activity, so the
    screen stays on for the timeout after a (re)start. core's "unknown" keeps its last answer ("idle" before any),
    but a session core has not confirmed for session_cap_s is over, as of that moment.
    On the way out the screen is turned on, whatever the retry backoff says."""
    start = clock()
    last_input = last_session = start
    session_open = False
    last_open_answer = start
    try:
        while not stop():
            active = watcher.wait(tick)
            now = clock()
            if active:
                last_input = now
            status = session_status()
            if status in ("open", "idle"):
                session_open = status == "open"
                if session_open:
                    last_open_answer = now
            elif session_open and now - last_open_answer >= session_cap_s:
                session_open = False
                last_session = last_open_answer + session_cap_s
                log.info("core: no answer for %g min since the session was last seen open; taking it as over",
                         session_cap_s / 60)  # fmt: skip
            if session_open:
                last_session = now
            want = decide(now, last_input, session_open, last_session, idle_s)
            if want == "off":
                reason = f"no workout session and no input for {idle_s:g} s"
            else:
                reason = "input" if active else "a workout session is open" if session_open else "recent activity"
            screen.apply(want, reason)
    finally:
        screen.apply("on", "stopping", force=True)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="gymcapture.display", description="the wall display sleeps while the gym idles")
    p.add_argument("--dev-dir", default="/dev/input", help="where the input event devices are")
    p.add_argument("--poll-s", type=float, default=POLL_S, help="seconds between core /healthz polls")
    args = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s", stream=sys.stderr)

    idle_s = idle_seconds(os.environ)
    origin = core_url(os.environ)
    log.info(
        "display sleeps after %s; core %s",
        f"{idle_s:g} s idle" if idle_s > 0 else "never (GYM_DISPLAY_IDLE_S=0)",
        origin or "not set (counts as no session)",
    )
    stopping = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stopping.set())
    signal.signal(signal.SIGINT, lambda *_: stopping.set())
    poller = HealthPoller(origin, interval=args.poll_s)
    watcher = InputWatcher(dev_dir=args.dev_dir)
    poller.start()
    try:
        run(watcher, lambda: poller.status, Screen(), time.monotonic, idle_s, stopping.is_set)
    finally:
        poller.stop()
        watcher.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
