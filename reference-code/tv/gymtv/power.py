"""The wall TV follows the gym: `python -m gymtv.power` (the `tv` service in deploy/compose.yaml; tv/README.md).

A Fire TV shows core's dashboard in a kiosk app (Fully Kiosk Browser). This service, on the box, drives it over the
network with adb (Fire TV's "ADB debugging") and Wake-on-LAN:

- Sleep: once no workout has been open (core's /healthz `state`) for the idle time, the remote has not been pressed
  for as long (`dumpsys power`'s last user activity), and the dashboard app is in front, the app is closed and the
  TV put to sleep (KEYCODE_SLEEP). The app goes first: its wake lock turns a sleeping TV back on minutes later. Any
  other app in front (YouTube, AirPlay) is left to Fire TV's own sleep settings. No answer from core: nothing is
  put to sleep.
- The remote switching the TV off: the app, still running behind the home screen Fire TV puts in front as it
  sleeps, is closed, for the same reason.
- Wake: when a workout starts (core's state goes from "idle" to anything else), the TV is woken: a Wake-on-LAN
  packet every 10 s while it is off the network (Fire TV drops off after about 7 minutes asleep), KEYCODE_WAKEUP
  once adb reaches it, then the app is opened if Fire TV's home screen is in front. Given up after two minutes, or
  once the TV is up. A TV switched off during a workout stays off: only a start the service sees wakes it (not a
  workout already open when it starts).
- The remote waking it: Fire TV comes up on its home screen (the app was closed when it went to sleep), so for 30 s
  after a wake the home screen in front is replaced by the app.

Standard library only, plus the `adb` command (Debian's package in the image). adb's key lives in $HOME/.android:
the first connection asks on the TV to allow it ("Always allow from this computer").
"""

from __future__ import annotations

import json
import logging
import math
import os
import re
import signal
import socket
import subprocess
import sys
import time
import urllib.request
from dataclasses import dataclass

log = logging.getLogger("gymtv.power")

APP_DEFAULT = "de.ozerov.fully"  # Fully Kiosk Browser
HOME_DEFAULT = "com.amazon.tv.launcher"  # Fire TV's home screen
IDLE_S_DEFAULT = 600.0
ADB_PORT = 5555
WOL_PORT = 9
BROADCAST = "<broadcast>"  # Python's name for the limited broadcast address (all ones)

POLL_S = 5.0
WAKE_PURSUE_S = 120.0  # after a workout starts, the TV is woken for this long at most
WOL_EVERY_S = 10.0
WAKE_GRACE_S = 30.0  # after a wake, Fire TV's home screen in front is replaced by the app for this long
OPEN_EVERY_S = 10.0
SLEEP_EVERY_S = 60.0  # a sleep (or closing the app) that did not take is retried this often
ADB_TIMEOUT_S = 8.0
HEALTH_TIMEOUT_S = 2.0

PACKAGE = re.compile(r"[A-Za-z][\w]*(\.[A-Za-z][\w]*)+")
HOST = re.compile(r"[A-Za-z0-9.-]+")


# --- what the TV and core say ------------------------------------------------------------------------------------


@dataclass(frozen=True)
class TvState:
    reachable: bool
    awake: bool = False
    idle_ms: int | None = None  # since the last user activity (a remote press, a wake: both reset it)
    focus: str | None = None  # the package in front; asleep, Fire TV puts its home screen there
    app_running: bool | None = None  # the kiosk app's process; None: not known


def tv_query(app: str) -> str:
    """One adb shell call; its output is parse_tv's input. `app` is a package name (load_config checks it)."""
    return (
        "dumpsys power | grep -E 'mWakefulness=|mLastUserActivityTime='; dumpsys window | grep -E 'mCurrentFocus='; "
        f'echo "app_pid=$(pidof {app})"'
    )


def parse_tv(text: str) -> TvState:
    wake = re.search(r"mWakefulness=(\w+)", text)
    idle = re.search(r"mLastUserActivityTime=\d+ \((\d+) ms ago\)", text)
    focus = re.search(r"mCurrentFocus=Window\{\S+ \S+ ([\w.]+)/", text)
    pid = re.search(r"^app_pid=(\d*)", text, re.MULTILINE)
    return TvState(
        reachable=True,
        awake=bool(wake) and wake.group(1) == "Awake",
        idle_ms=int(idle.group(1)) if idle else None,
        focus=focus.group(1) if focus else None,
        app_running=bool(pid.group(1)) if pid else None,
    )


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


def fetch_health(core: str, urlopen=urllib.request.urlopen) -> str:
    try:
        with urlopen(f"{core}/healthz", timeout=HEALTH_TIMEOUT_S) as response:
            return parse_health(response.read(65536))
    except Exception:  # unreachable, timed out, an HTTP error: no answer
        return "unknown"


# --- Wake-on-LAN -------------------------------------------------------------------------------------------------


def parse_mac(text: str) -> bytes:
    digits = re.sub(r"[:-]", "", text.strip())
    if not re.fullmatch(r"[0-9A-Fa-f]{12}", digits):
        raise ValueError(f"not a MAC address: {text!r}")
    return bytes.fromhex(digits)


def magic_packet(mac: bytes) -> bytes:
    return b"\xff" * 6 + mac * 16


def send_wol(mac: bytes, broadcast: str, host: str) -> None:
    """To the broadcast address (a TV in deep standby may have aged out of the box's ARP cache) and the TV's own."""
    targets = [broadcast]
    try:
        targets.append(socket.gethostbyname(host))
    except OSError:
        pass
    packet = magic_packet(mac)
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        for target in targets:
            try:
                sock.sendto(packet, (target, WOL_PORT))
            except OSError as e:
                log.warning("Wake-on-LAN to %s failed: %s", target, e)
    finally:
        sock.close()


# --- the decision ------------------------------------------------------------------------------------------------


class Controller:
    """step() takes one poll (the time, core's health, the TV's state) and returns the actions to take, in order:
    'wol', 'wake', 'open_app', 'sleep' (close the app, then sleep) or 'stop_app'.

    A wake is the TV going from asleep (or off the network) to awake with a fresh user activity: a remote press or a
    wake resets it, a poll that merely failed once does not."""

    def __init__(self, app: str, home: str, idle_s: float, t0: float):
        self.app, self.home, self.idle_s = app, home, idle_s
        self.last_open_t = t0  # a fresh service waits the idle time before the first sleep
        self.health: str | None = None  # the last known answer ("open" or "idle")
        self.awake: bool | None = None  # the TV, at the last poll; None: not seen yet
        self.woke_t = -math.inf
        self.pursue_until = -math.inf
        self.last_wol_t = self.last_open_app_t = self.last_sleep_t = self.last_stop_t = -math.inf

    def step(self, now: float, health: str, tv: TvState) -> list[str]:
        actions: list[str] = []
        if health == "open":
            if self.health == "idle":  # a start seen, not a workout already open when the service started
                self.pursue_until = now + WAKE_PURSUE_S
                log.info("a workout started: waking the TV")
            self.last_open_t = now
        if health != "unknown":
            self.health = health
        fresh = tv.idle_ms is not None and tv.idle_ms <= WAKE_GRACE_S * 1000
        if tv.awake and self.awake is False and fresh:
            self.woke_t = now
        self.awake = tv.reachable and tv.awake  # off the network counts as asleep

        pursuing = now < self.pursue_until
        if pursuing:
            if not tv.reachable:
                if now - self.last_wol_t >= WOL_EVERY_S:
                    self.last_wol_t = now
                    actions.append("wol")
            elif not tv.awake:
                actions.append("wake")
            elif tv.focus not in (self.home, None):
                self.pursue_until = -math.inf  # up, with the app or another one in front: done

        if tv.reachable and tv.awake and tv.focus == self.home and (pursuing or now - self.woke_t <= WAKE_GRACE_S):
            if now - self.last_open_app_t >= OPEN_EVERY_S:
                self.last_open_app_t = now
                actions.append("open_app")

        if (
            not pursuing
            and tv.reachable
            and not tv.awake
            and tv.app_running
            and now - self.last_stop_t >= SLEEP_EVERY_S
        ):
            self.last_stop_t = now
            actions.append("stop_app")

        if (
            not pursuing
            and health == "idle"
            and now - self.last_open_t >= self.idle_s
            and tv.reachable
            and tv.awake
            and tv.focus == self.app
            and tv.idle_ms is not None
            and tv.idle_ms >= self.idle_s * 1000
            and now - self.last_sleep_t >= SLEEP_EVERY_S
        ):
            self.last_sleep_t = now
            actions.append("sleep")
        return actions


# --- configuration -----------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Config:
    addr: str  # host:port for adb
    host: str
    mac: bytes
    idle_s: float
    app: str
    home: str
    core: str
    wol_broadcast: str


def load_config(env) -> Config:
    addr = env.get("GYM_TV_ADDR", "").strip()
    if not addr:
        raise ValueError("GYM_TV_ADDR is not set (the TV's address, for adb)")
    host, _, port = addr.partition(":")
    if not HOST.fullmatch(host) or (port and not port.isdigit()):
        raise ValueError(f"GYM_TV_ADDR must be host or host:port, not {addr!r}")
    if not env.get("GYM_TV_MAC", "").strip():
        raise ValueError("GYM_TV_MAC is not set (the TV's MAC address, for Wake-on-LAN)")
    try:
        mac = parse_mac(env["GYM_TV_MAC"])
    except ValueError as e:
        raise ValueError(f"GYM_TV_MAC: {e}") from None
    idle_text = env.get("GYM_TV_IDLE_S", "").strip()
    try:
        idle_s = float(idle_text) if idle_text else IDLE_S_DEFAULT
    except ValueError:
        idle_s = -1.0
    if not (idle_s > 0 and math.isfinite(idle_s)):
        raise ValueError(f"GYM_TV_IDLE_S must be a number of seconds > 0, not {idle_text!r}")
    app = env.get("GYM_TV_APP", "").strip() or APP_DEFAULT
    if not PACKAGE.fullmatch(app):
        raise ValueError(f"GYM_TV_APP must be an Android package name, not {app!r}")
    broadcast = env.get("GYM_TV_WOL_BROADCAST", "").strip() or BROADCAST
    if broadcast != BROADCAST and not HOST.fullmatch(broadcast):
        raise ValueError(f"GYM_TV_WOL_BROADCAST must be an address, not {broadcast!r}")
    core = (env.get("GYM_CORE_URL", "").strip() or "http://127.0.0.1:8090").rstrip("/")
    return Config(
        addr=f"{host}:{port or ADB_PORT}",
        host=host,
        mac=mac,
        idle_s=idle_s,
        app=app,
        home=HOME_DEFAULT,
        core=core,
        wol_broadcast=broadcast,
    )


# --- adb ---------------------------------------------------------------------------------------------------------


class Adb:
    def __init__(self, addr: str, app: str, run=subprocess.run):
        self.addr, self.query, self.run = addr, tv_query(app), run
        self.said: str | None = None  # the last connection state logged

    def _run(self, *args: str) -> tuple[int, str]:
        """adb's exit code and its stdout and stderr together; (-1, "") when it timed out or could not start."""
        try:
            result = self.run(["adb", *args], capture_output=True, text=True, timeout=ADB_TIMEOUT_S)
        except (subprocess.TimeoutExpired, OSError) as e:
            log.debug("adb %s: %s", args[0], e)
            return -1, ""
        return result.returncode, (result.stdout or "") + (result.stderr or "")

    def _say(self, state: str, message: str) -> None:
        if state != self.said:
            self.said = state
            log.info(message)

    def _get_state(self) -> str:
        code, out = self._run("-s", self.addr, "get-state")
        if code == 0 and out.strip() == "device":
            return "device"
        return "unauthorized" if "unauthorized" in out else "offline" if "offline" in out else "away"

    def state(self) -> TvState:
        status = self._get_state()
        if status != "device":
            if status == "offline":  # a stale connection: `adb connect` would only say "already connected"
                self._run("disconnect", self.addr)
            self._run("connect", self.addr)
            status = self._get_state()
        if status == "unauthorized":
            self._say("unauthorized", "the TV has not allowed this connection yet: accept it on the TV")
            return TvState(reachable=False)
        if status != "device":
            self._say("away", "the TV is off the network (deep standby or switched off)")
            return TvState(reachable=False)
        code, out = self._run("-s", self.addr, "shell", self.query)
        if code != 0 or "mWakefulness=" not in out:
            self._run("disconnect", self.addr)  # a dead connection still listed as a device: start afresh
            return TvState(reachable=False)
        self._say("connected", "connected to the TV")
        return parse_tv(out)

    def shell(self, command: str) -> None:
        code, _ = self._run("-s", self.addr, "shell", command)
        if code != 0:
            log.warning("adb shell %r failed", command)


ACTIONS = {
    "wake": "input keyevent KEYCODE_WAKEUP",
    "open_app": "monkey -p {app} -c android.intent.category.LAUNCHER 1 >/dev/null 2>&1",
    "sleep": "am force-stop {app}; input keyevent KEYCODE_SLEEP",  # the app first: its wake lock wakes the TV
    "stop_app": "am force-stop {app}",
}


def act(action: str, config: Config, adb: Adb) -> None:
    log.info("TV: %s", action)
    if action == "wol":
        send_wol(config.mac, config.wol_broadcast, config.host)
    else:
        adb.shell(ACTIONS[action].format(app=config.app))


# --- the loop ----------------------------------------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    try:
        config = load_config(os.environ)
    except ValueError as e:
        log.error("%s", e)
        return 2
    stop = False

    def on_signal(signum, frame):
        nonlocal stop
        stop = True

    signal.signal(signal.SIGTERM, on_signal)
    signal.signal(signal.SIGINT, on_signal)
    adb = Adb(config.addr, config.app)
    controller = Controller(config.app, config.home, config.idle_s, time.monotonic())
    log.info("following the gym: the TV sleeps after %g s idle", config.idle_s)
    said_health = None
    while not stop:
        started = time.monotonic()
        health = fetch_health(config.core)
        if health != said_health:
            said_health = health
            log.info("core: %s", {"open": "a workout is open", "idle": "no workout", "unknown": "no answer"}[health])
        tv = adb.state()
        for action in controller.step(time.monotonic(), health, tv):
            act(action, config, adb)
        time.sleep(max(0.0, POLL_S - (time.monotonic() - started)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
