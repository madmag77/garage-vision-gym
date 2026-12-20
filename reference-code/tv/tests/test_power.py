"""The wall TV follows the gym (gymtv.power): asleep while nobody trains, on with the dashboard when a workout starts,
and the dashboard back in front when the remote wakes it onto Fire TV's home screen."""

from __future__ import annotations

import socket

import pytest

from gymtv.power import (
    ACTIONS,
    HOME_DEFAULT,
    Adb,
    Config,
    Controller,
    TvState,
    fetch_health,
    load_config,
    magic_packet,
    parse_health,
    parse_mac,
    parse_tv,
    tv_query,
)

APP = "de.ozerov.fully"
IDLE = 600.0

DASHBOARD = TvState(reachable=True, awake=True, idle_ms=0, focus=APP)
HOME = TvState(reachable=True, awake=True, idle_ms=0, focus=HOME_DEFAULT)
YOUTUBE = TvState(reachable=True, awake=True, idle_ms=0, focus="com.amazon.firetv.youtube")
ASLEEP = TvState(reachable=True, awake=False, idle_ms=0, focus=None)
GONE = TvState(reachable=False)


def idle_for(state: TvState, seconds: float) -> TvState:
    return TvState(state.reachable, state.awake, int(seconds * 1000), state.focus)


def controller(t0: float = 1000.0) -> Controller:
    return Controller(app=APP, home=HOME_DEFAULT, idle_s=IDLE, t0=t0)


# --- reading the TV ----------------------------------------------------------------------------------------------

FIRE_OS_7 = """\
  mWakefulness=Awake
  mLastUserActivityTime=1879262 (81048 ms ago)
  mCurrentFocus=Window{d919544 u0 com.amazon.tv.launcher/com.amazon.tv.launcher.ui.HomeActivity_vNext}
"""


def test_parse_tv_reads_wakefulness_last_activity_and_the_app_in_front():
    assert parse_tv(FIRE_OS_7) == TvState(reachable=True, awake=True, idle_ms=81048, focus="com.amazon.tv.launcher")


def test_parse_tv_reads_whether_the_app_is_running():
    assert parse_tv(FIRE_OS_7 + "app_pid=18914\n").app_running is True
    assert parse_tv(FIRE_OS_7 + "app_pid=\n").app_running is False


def test_the_query_asks_for_the_apps_process():
    assert 'echo "app_pid=$(pidof de.ozerov.fully)"' in tv_query(APP)


def test_parse_tv_asleep_without_a_focused_window():
    text = "  mWakefulness=Asleep\n  mLastUserActivityTime=1514609 (445701 ms ago)\n  mCurrentFocus=null\n"
    assert parse_tv(text) == TvState(reachable=True, awake=False, idle_ms=445701, focus=None)


def test_parse_tv_dozing_is_not_awake_and_a_missing_activity_time_is_unknown():
    assert parse_tv("  mWakefulness=Dozing\n") == TvState(reachable=True, awake=False, idle_ms=None, focus=None)


def test_parse_health():
    assert parse_health(b'{"ok":true,"state":"idle"}') == "idle"
    assert parse_health(b'{"state":"set"}') == "open"
    assert parse_health(b'{"state":"watching"}') == "open"
    assert parse_health(b"<html>") == "unknown"
    assert parse_health(b'{"state":""}') == "unknown"
    assert parse_health(b"[1]") == "unknown"


# --- Wake-on-LAN -------------------------------------------------------------------------------------------------


def test_parse_mac_takes_the_usual_spellings():
    want = bytes.fromhex("94626dae0f00")
    assert parse_mac("94:62:6d:ae:0f:00") == want
    assert parse_mac("94-62-6D-AE-0F-00") == want
    assert parse_mac("94626dae0f00") == want
    with pytest.raises(ValueError):
        parse_mac("94:62:6d:ae:0f")
    with pytest.raises(ValueError):
        parse_mac("zz:62:6d:ae:0f:00")


def test_magic_packet_is_six_ff_then_the_mac_sixteen_times():
    mac = bytes.fromhex("94626dae0f00")
    packet = magic_packet(mac)
    assert len(packet) == 102
    assert packet[:6] == b"\xff" * 6
    assert packet[6:] == mac * 16


# --- configuration -----------------------------------------------------------------------------------------------


def test_load_config_defaults():
    config = load_config({"GYM_TV_ADDR": "tv.lan", "GYM_TV_MAC": "94:62:6d:ae:0f:00"})
    assert config == Config(
        addr="tv.lan:5555",
        host="tv.lan",
        mac=bytes.fromhex("94626dae0f00"),
        idle_s=600.0,
        app=APP,
        home=HOME_DEFAULT,
        core="http://127.0.0.1:8090",
        wol_broadcast="<broadcast>",
    )


def test_load_config_overrides():
    config = load_config(
        {
            "GYM_TV_ADDR": "tv.lan:5556",
            "GYM_TV_MAC": "94626dae0f00",
            "GYM_TV_IDLE_S": "900",
            "GYM_TV_APP": "com.example.kiosk",
            "GYM_CORE_URL": "http://127.0.0.1:9000/",
            "GYM_TV_WOL_BROADCAST": "192.0.2.255",
        }
    )
    assert (config.addr, config.host, config.idle_s, config.app) == (
        "tv.lan:5556",
        "tv.lan",
        900.0,
        "com.example.kiosk",
    )
    assert (config.core, config.wol_broadcast) == ("http://127.0.0.1:9000", "192.0.2.255")


@pytest.mark.parametrize(
    "env, message",
    [
        ({"GYM_TV_MAC": "94626dae0f00"}, "GYM_TV_ADDR"),
        ({"GYM_TV_ADDR": "tv.lan"}, "GYM_TV_MAC"),
        ({"GYM_TV_ADDR": "tv.lan", "GYM_TV_MAC": "nope"}, "GYM_TV_MAC"),
        ({"GYM_TV_ADDR": "tv.lan; reboot", "GYM_TV_MAC": "94626dae0f00"}, "GYM_TV_ADDR"),
        ({"GYM_TV_ADDR": "tv.lan", "GYM_TV_MAC": "94626dae0f00", "GYM_TV_IDLE_S": "-1"}, "GYM_TV_IDLE_S"),
        ({"GYM_TV_ADDR": "tv.lan", "GYM_TV_MAC": "94626dae0f00", "GYM_TV_IDLE_S": "soon"}, "GYM_TV_IDLE_S"),
        ({"GYM_TV_ADDR": "tv.lan", "GYM_TV_MAC": "94626dae0f00", "GYM_TV_APP": "x; rm -rf /"}, "GYM_TV_APP"),
    ],
)
def test_load_config_refuses_bad_values(env, message):
    with pytest.raises(ValueError, match=message):
        load_config(env)


# --- going to sleep ----------------------------------------------------------------------------------------------


def test_the_dashboard_sleeps_after_the_idle_time_with_no_workout_and_no_remote():
    c = controller(t0=0)
    assert c.step(IDLE - 1, "idle", idle_for(DASHBOARD, IDLE)) == []  # the service itself waits the idle time first
    assert c.step(IDLE, "idle", idle_for(DASHBOARD, IDLE)) == ["sleep"]


def test_a_recent_remote_press_keeps_it_on():
    c = controller(t0=0)
    assert c.step(5000, "idle", idle_for(DASHBOARD, IDLE - 1)) == []
    assert c.step(5000, "idle", TvState(True, True, None, APP)) == []  # no activity time: not known to be idle


def test_a_workout_keeps_it_on_and_the_idle_time_counts_from_its_end():
    c = controller(t0=0)
    assert c.step(5000, "open", idle_for(DASHBOARD, 5000)) == []
    assert c.step(5000 + IDLE - 1, "idle", idle_for(DASHBOARD, 5000)) == []
    assert c.step(5000 + IDLE, "idle", idle_for(DASHBOARD, 5000)) == ["sleep"]


def test_no_answer_from_core_never_sleeps_it():
    c = controller(t0=0)
    assert c.step(5000, "unknown", idle_for(DASHBOARD, 5000)) == []


@pytest.mark.parametrize("state", [YOUTUBE, HOME, ASLEEP, GONE])
def test_only_the_dashboard_is_put_to_sleep(state):
    """YouTube or AirPlay is left to Fire TV's own sleep settings; asleep or unreachable is already off."""
    c = controller(t0=0)
    assert c.step(5000, "idle", idle_for(state, 5000) if state.reachable else state) == []


def test_a_sleep_that_did_not_take_is_retried_a_minute_later():
    c = controller(t0=0)
    tv = idle_for(DASHBOARD, 5000)
    assert c.step(5000, "idle", tv) == ["sleep"]
    assert c.step(5030, "idle", tv) == []
    assert c.step(5060, "idle", tv) == ["sleep"]


# --- waking for a workout ----------------------------------------------------------------------------------------


def test_a_workout_starting_wakes_a_tv_in_deep_standby_and_opens_the_dashboard():
    c = controller(t0=0)
    assert c.step(100, "idle", GONE) == []
    assert c.step(105, "open", GONE) == ["wol"]
    assert c.step(110, "open", GONE) == []  # one packet every 10 s while it is away
    assert c.step(115, "open", GONE) == ["wol"]
    assert c.step(125, "open", HOME) == ["open_app"]  # it boots onto Fire TV's home screen
    assert c.step(130, "open", DASHBOARD) == []


def test_a_workout_starting_wakes_a_tv_that_is_asleep_but_still_reachable():
    c = controller(t0=0)
    c.step(100, "idle", ASLEEP)
    assert c.step(105, "open", ASLEEP) == ["wake"]
    assert c.step(110, "open", HOME) == ["open_app"]


def test_a_workout_starting_while_the_dashboard_is_up_does_nothing():
    c = controller(t0=0)
    c.step(100, "idle", DASHBOARD)
    assert c.step(105, "open", DASHBOARD) == []


def test_a_workout_starting_leaves_another_app_alone():
    c = controller(t0=0)
    c.step(100, "idle", YOUTUBE)
    assert c.step(105, "open", YOUTUBE) == []


def test_waking_ends_once_the_tv_is_up():
    c = controller(t0=0)
    c.step(100, "idle", GONE)
    c.step(105, "open", GONE)
    c.step(115, "open", DASHBOARD)
    assert c.step(150, "open", ASLEEP) == []  # switched off with the remote within the two minutes: left off


def test_a_tv_switched_off_during_a_workout_stays_off():
    """Waking follows a workout's start only: the remote's power button is the lifter's choice."""
    c = controller(t0=0)
    c.step(100, "idle", DASHBOARD)
    c.step(105, "open", DASHBOARD)
    assert c.step(400, "open", ASLEEP) == []
    assert c.step(500, "open", GONE) == []


def test_waking_gives_up_after_two_minutes():
    c = controller(t0=0)
    c.step(100, "idle", GONE)
    actions = [a for t in range(105, 400, 5) for a in c.step(t, "open", GONE)]
    assert actions == ["wol"] * 12  # 105, 115, ..., 215


def test_a_workout_already_open_when_the_service_starts_does_not_wake_it():
    """A redeploy mid-workout must not switch on a TV the lifter switched off."""
    c = controller(t0=0)
    assert c.step(0, "unknown", GONE) == []
    assert c.step(5, "open", GONE) == []
    assert c.step(10, "idle", GONE) == []
    assert c.step(15, "open", GONE) == ["wol"]  # the next workout's start does


def test_a_failed_poll_is_not_a_wake():
    """One poll that did not reach the TV (a timeout, a Wi-Fi blip) must not pull the lifter off the home screen."""
    c = controller(t0=0)
    c.step(100, "idle", idle_for(HOME, 300))
    c.step(105, "idle", GONE)
    assert c.step(110, "idle", idle_for(HOME, 310)) == []


# --- the kiosk app must not wake a TV that was switched off ---------------------------------------------------------


# Seen once: switched off with the remote, Fire TV puts its home screen in front, and the app keeps running.
SWITCHED_OFF = TvState(reachable=True, awake=False, idle_ms=0, focus=HOME_DEFAULT, app_running=True)


def test_the_app_is_closed_when_the_tv_is_switched_off_with_it_running():
    """Fully Kiosk's wake lock turns a TV switched off with the remote back on minutes later (seen once)."""
    c = controller(t0=0)
    c.step(90, "open", DASHBOARD)
    assert c.step(100, "open", SWITCHED_OFF) == ["stop_app"]
    assert c.step(105, "open", SWITCHED_OFF) == []
    assert c.step(160, "open", SWITCHED_OFF) == ["stop_app"]  # still running a minute later: again
    closed = TvState(reachable=True, awake=False, idle_ms=0, focus=HOME_DEFAULT, app_running=False)
    assert c.step(230, "idle", closed) == []


def test_the_app_is_not_closed_while_the_tv_is_being_woken():
    c = controller(t0=0)
    c.step(100, "idle", SWITCHED_OFF)
    assert c.step(105, "open", SWITCHED_OFF) == ["wake"]


# --- the remote --------------------------------------------------------------------------------------------------


def test_the_remote_waking_it_onto_the_home_screen_brings_the_dashboard_back():
    c = controller(t0=0)
    assert c.step(100, "idle", GONE) == []
    assert c.step(105, "idle", HOME) == ["open_app"]
    assert c.step(110, "idle", DASHBOARD) == []


def test_the_home_screen_is_switched_only_just_after_a_wake():
    c = controller(t0=0)
    c.step(100, "idle", ASLEEP)
    c.step(105, "idle", YOUTUBE)  # woke into an app
    assert c.step(140, "idle", HOME) == []  # the lifter went home on purpose
    c2 = controller(t0=0)
    c2.step(100, "idle", GONE)
    c2.step(105, "idle", TvState(True, True, 0, None))  # awake, nothing focused yet
    assert c2.step(110, "idle", HOME) == ["open_app"]  # still within the 30 s after the wake
    c3 = controller(t0=0)
    c3.step(100, "idle", GONE)
    c3.step(105, "idle", TvState(True, True, 0, None))
    assert c3.step(140, "idle", HOME) == []


def test_opening_the_dashboard_is_not_repeated_every_poll():
    c = controller(t0=0)
    c.step(100, "idle", GONE)
    assert c.step(105, "idle", HOME) == ["open_app"]
    assert c.step(110, "idle", HOME) == []
    assert c.step(115, "idle", HOME) == ["open_app"]  # 10 s later, still on the home screen: once more


def test_after_the_remote_wakes_it_the_idle_time_counts_from_the_press():
    c = controller(t0=0)
    c.step(5000, "idle", GONE)
    assert c.step(5005, "idle", idle_for(HOME, 0)) == ["open_app"]
    assert c.step(5010, "idle", idle_for(DASHBOARD, 5)) == []
    assert c.step(5005 + IDLE, "idle", idle_for(DASHBOARD, IDLE)) == ["sleep"]


def test_the_service_starting_with_the_tv_already_on_does_not_switch_apps():
    c = controller(t0=0)
    assert c.step(0, "idle", HOME) == []


def test_magic_packets_go_to_the_broadcast_address_and_the_tv(monkeypatch):
    from gymtv import power

    sent = []

    class FakeSocket:
        def __init__(self, *args):
            pass

        def setsockopt(self, *args):
            pass

        def sendto(self, data, addr):
            sent.append((data, addr))

        def close(self):
            pass

    monkeypatch.setattr(power.socket, "socket", FakeSocket)
    monkeypatch.setattr(power.socket, "gethostbyname", lambda host: "192.0.2.10")
    power.send_wol(bytes.fromhex("94626dae0f00"), "192.0.2.255", "tv.lan")
    assert [addr for _, addr in sent] == [("192.0.2.255", 9), ("192.0.2.10", 9)]
    assert all(data == magic_packet(bytes.fromhex("94626dae0f00")) for data, _ in sent)


def test_a_tv_name_that_does_not_resolve_still_gets_the_broadcast(monkeypatch):
    from gymtv import power

    sent = []

    class FakeSocket:
        def __init__(self, *args):
            pass

        def setsockopt(self, *args):
            pass

        def sendto(self, data, addr):
            sent.append(addr)

        def close(self):
            pass

    def unresolved(host):
        raise socket.gaierror("no such host")

    monkeypatch.setattr(power.socket, "socket", FakeSocket)
    monkeypatch.setattr(power.socket, "gethostbyname", unresolved)
    power.send_wol(bytes.fromhex("94626dae0f00"), "192.0.2.255", "tv.lan")
    assert sent == [("192.0.2.255", 9)]


# --- adb ---------------------------------------------------------------------------------------------------------


class FakeAdb:
    """Answers adb commands from a script: {args tuple prefix: [(code, output), ...]} (the last answer repeats)."""

    def __init__(self, answers):
        self.answers, self.calls = answers, []

    def __call__(self, argv, **kwargs):
        args = tuple(argv[1:])
        self.calls.append(args)
        for prefix, replies in self.answers.items():
            if args[: len(prefix)] == prefix:
                code, out = replies.pop(0) if len(replies) > 1 else replies[0]
                return type("Done", (), {"returncode": code, "stdout": out, "stderr": ""})()
        raise AssertionError(f"unexpected adb {args}")


ADDR = "tv.lan:5555"
SHELL_OUT = FIRE_OS_7 + "app_pid=\n"


def test_adb_reads_a_connected_tv_with_one_shell_call():
    run = FakeAdb({("-s", ADDR, "get-state"): [(0, "device\n")], ("-s", ADDR, "shell"): [(0, SHELL_OUT)]})
    assert Adb(ADDR, APP, run).state() == parse_tv(SHELL_OUT)
    assert [c[2] for c in run.calls] == ["get-state", "shell"]


def test_adb_connects_when_not_connected():
    run = FakeAdb(
        {
            ("-s", ADDR, "get-state"): [(1, "error: device 'tv.lan:5555' not found\n"), (0, "device\n")],
            ("connect",): [(0, "connected to tv.lan:5555\n")],
            ("-s", ADDR, "shell"): [(0, SHELL_OUT)],
        }
    )
    assert Adb(ADDR, APP, run).state().reachable
    assert ("connect", ADDR) in run.calls


def test_adb_drops_a_stale_offline_connection_before_connecting():
    run = FakeAdb(
        {
            ("-s", ADDR, "get-state"): [(1, "error: device offline\n"), (0, "device\n")],
            ("disconnect",): [(0, "disconnected tv.lan:5555\n")],
            ("connect",): [(0, "connected to tv.lan:5555\n")],
            ("-s", ADDR, "shell"): [(0, SHELL_OUT)],
        }
    )
    assert Adb(ADDR, APP, run).state().reachable
    assert run.calls.index(("disconnect", ADDR)) < run.calls.index(("connect", ADDR))


def test_adb_unauthorized_is_unreachable_and_said_once(caplog):
    run = FakeAdb(
        {
            ("-s", ADDR, "get-state"): [(1, "error: device unauthorized.\n")],
            ("connect",): [(0, "failed to authenticate to tv.lan:5555\n")],
        }
    )
    adb = Adb(ADDR, APP, run)
    with caplog.at_level("INFO", logger="gymtv.power"):
        assert adb.state() == TvState(reachable=False)
        assert adb.state() == TvState(reachable=False)
    assert sum("accept it on the TV" in r.message for r in caplog.records) == 1


def test_adb_away_when_connect_fails():
    run = FakeAdb(
        {
            ("-s", ADDR, "get-state"): [(1, "error: device 'tv.lan:5555' not found\n")],
            ("connect",): [(1, "failed to connect to 'tv.lan:5555': Operation timed out\n")],
        }
    )
    assert Adb(ADDR, APP, run).state() == TvState(reachable=False)


def test_adb_disconnects_after_a_failed_shell_on_a_listed_device():
    run = FakeAdb(
        {
            ("-s", ADDR, "get-state"): [(0, "device\n")],
            ("-s", ADDR, "shell"): [(1, "error: closed\n")],
            ("disconnect",): [(0, "")],
        }
    )
    assert Adb(ADDR, APP, run).state() == TvState(reachable=False)
    assert ("disconnect", ADDR) in run.calls


def test_adb_timeout_is_unreachable():
    import subprocess

    def hang(argv, **kwargs):
        raise subprocess.TimeoutExpired(argv, kwargs.get("timeout"))

    assert Adb(ADDR, APP, hang).state() == TvState(reachable=False)


def test_the_actions_close_the_app_before_sleeping():
    assert ACTIONS["sleep"].format(app=APP) == "am force-stop de.ozerov.fully; input keyevent KEYCODE_SLEEP"
    assert ACTIONS["stop_app"].format(app=APP) == "am force-stop de.ozerov.fully"
    assert ACTIONS["wake"] == "input keyevent KEYCODE_WAKEUP"
    assert "monkey -p de.ozerov.fully" in ACTIONS["open_app"].format(app=APP)


def test_fetch_health_from_core_and_no_answer():
    class Response:
        def __init__(self, body):
            self.body = body

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self, n):
            return self.body

    urls = []

    def ok(url, timeout):
        urls.append(url)
        return Response(b'{"state":"set"}')

    def down(url, timeout):
        raise OSError("connection refused")

    assert fetch_health("http://127.0.0.1:8090", ok) == "open"
    assert urls == ["http://127.0.0.1:8090/healthz"]
    assert fetch_health("http://127.0.0.1:8090", down) == "unknown"
