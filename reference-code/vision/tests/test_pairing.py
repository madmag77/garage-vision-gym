import numpy as np
import pytest

from gymvision.live.frames import PoseFrame
from gymvision.live.pairing import Pairer


def _pf(camera, t, seq=0):
    return PoseFrame(camera, seq, t, t, None, 1080, 1920, False, 5, 0)


def _stream(pairer, side_ts, front_ts, latency=0.05):
    """Feed both streams in arrival order (capture time + latency); collect what comes out. The front stream is
    already running (one frame 0.1 s before the first, too far to pair with anything), as live: a side frame that
    finds no front stream at all passes straight through unpaired (test_without_a_front_stream_...)."""
    front_ts = [min(front_ts) - 0.1, *front_ts]
    arrivals = sorted([(t + latency, "side", t) for t in side_ts] + [(t + latency, "front", t) for t in front_ts])
    out = []
    for now, camera, t in arrivals:
        (pairer.add_side if camera == "side" else pairer.add_front)(_pf(camera, t), now)
        out += pairer.ready(now)
    out += pairer.ready(arrivals[-1][0] + 1.0)
    return out


SIDE = [100.0 + i / 30 for i in range(60)]


def test_every_side_frame_gets_the_nearest_front_frame():
    out = _stream(Pairer(), SIDE, [t + 0.005 for t in SIDE])
    assert [p.side.t for p in out] == SIDE
    assert all(p.front is not None and p.dt == pytest.approx(0.005) for p in out)
    assert Pairer.__name__ and out[0].front.t == pytest.approx(SIDE[0] + 0.005)


def test_frames_further_apart_than_17_ms_stay_unpaired():
    pairer = Pairer()
    out = _stream(pairer, SIDE, [t + 0.005 for t in SIDE[::3]])  # a 10 fps front stream: 28 ms and more for 2 in 3
    assert len(out) == len(SIDE)
    assert [p.front is not None for p in out] == [i % 3 == 0 for i in range(len(SIDE))]
    assert pairer.stats["paired"] == 20 and pairer.stats["unpaired"] == 40


def test_the_calibrated_front_offset_is_applied():
    early = [t - 0.030 for t in SIDE]  # the front pipeline stamps 30 ms early
    out = _stream(Pairer(front_offset=0.030), SIDE, early)
    assert all(p.front is not None and p.dt == pytest.approx(0.0, abs=1e-9) for p in out)


def test_a_side_frame_waits_for_its_partner_but_not_forever():
    pairer = Pairer(wait=0.08)
    pairer.add_front(_pf("front", 99.99), now=100.0)
    pairer.add_side(_pf("side", 100.0), now=100.04)
    assert pairer.ready(100.05) == []  # the front frame closest to 100.0 may still be coming
    pairer.add_front(_pf("front", 100.004), now=100.06)
    (pair,) = pairer.ready(100.06)
    assert pair.front.t == 100.004
    pairer.add_side(_pf("side", 100.033), now=100.07)
    assert pairer.ready(100.10) == []
    (late,) = pairer.ready(100.16)  # waited 80 ms; the front stream is late
    assert late.front is None


def test_without_a_front_stream_side_frames_pass_straight_through():
    pairer = Pairer(front_stale=0.5)
    pairer.add_side(_pf("side", 100.0), now=100.04)
    (pair,) = pairer.ready(100.04)
    assert pair.front is None and pairer.pair_rate() == 0.0


def test_stats():
    pairer = Pairer()
    _stream(pairer, SIDE, [t + 0.005 for t in SIDE])
    assert pairer.pair_rate() == 1.0 and pairer.mean_abs_dt_ms() == pytest.approx(5.0)


def _run_lagged(pairer, phase, lag=0.1, n=90, side_latency=0.05, step=0.005):
    """30 fps streams; the front frame of each moment is captured `phase` after the side frame and arrives `lag` after
    the side frame of that moment (`lag` may be a function of the moment's index). Ticks every 5 ms, as the live loop
    does."""
    lag_of = lag if callable(lag) else (lambda i: lag)
    moments = [100.0 + i / 30 for i in range(n)]
    events = [(t + side_latency, "side", t) for t in moments]
    events += [(t + side_latency + lag_of(i), "front", t + phase) for i, t in enumerate(moments)]
    events.sort()
    out, i, now = [], 0, events[0][0]
    while i < len(events) or pairer._side:
        while i < len(events) and events[i][0] <= now:
            _, camera, t = events[i]
            (pairer.add_side if camera == "side" else pairer.add_front)(_pf(camera, t), events[i][0])
            i += 1
        out += pairer.ready(now)
        now += step
    return out


def test_the_default_wait_is_160_ms():
    assert Pairer().wait == 0.16


def test_a_front_stream_100_ms_behind_times_out_with_the_old_80_ms_wait():
    pairer = Pairer(wait=0.08)
    _run_lagged(pairer, 0.006)
    assert pairer.stats["timeout"] >= 0.9 * pairer.stats["side"] - 3
    assert pairer.stats["paired"] <= 0.1 * pairer.stats["side"]


def test_the_default_wait_pairs_a_front_stream_100_ms_behind():
    pairer = Pairer()
    _run_lagged(pairer, 0.006)
    assert pairer.pair_rate() >= 0.95


@pytest.mark.parametrize("phase_ms", range(-16, 17, 4))
def test_every_phase_between_the_streams_pairs_with_the_default_wait(phase_ms):
    pairer = Pairer()
    _run_lagged(pairer, phase_ms / 1000)
    assert pairer.pair_rate() >= 0.95


def test_side_frames_before_any_front_frame_are_stale():
    pairer = Pairer()
    for i in range(3):
        pairer.add_side(_pf("side", 100.0 + i / 30), now=100.0 + i / 30)
    assert len(pairer.ready(100.5)) == 3
    s = pairer.stats
    assert (s["unpaired"], s["stale"], s["timeout"], s["no_match"]) == (3, 3, 0, 0)


def test_a_gap_in_the_front_stream_is_no_match():
    pairer = Pairer()
    pairer.add_front(_pf("front", 99.9), now=99.95)
    pairer.add_side(_pf("side", 100.0), now=100.03)
    pairer.add_front(_pf("front", 100.1), now=100.13)  # nothing between 99.9 and 100.1
    (pair,) = pairer.ready(100.13)
    assert pair.front is None
    s = pairer.stats
    assert (s["unpaired"], s["stale"], s["timeout"], s["no_match"]) == (1, 0, 0, 1)


def test_a_late_front_frame_is_a_timeout():
    pairer = Pairer()
    pairer.add_front(_pf("front", 99.9), now=99.95)
    pairer.add_side(_pf("side", 100.0), now=100.03)
    assert pairer.ready(100.1) == []
    (pair,) = pairer.ready(100.2)
    assert pair.front is None
    pairer.add_front(_pf("front", 100.0), now=100.25)  # too late
    s = pairer.stats
    assert (s["unpaired"], s["stale"], s["timeout"], s["no_match"]) == (1, 0, 1, 0)


def test_front_arrival_lag_percentiles():
    pairer = Pairer()
    n = 90
    ramp = lambda i: 0.08 + 0.04 * i / (n - 1)  # noqa: E731  80 to 120 ms
    _run_lagged(pairer, 0.006, lag=ramp, n=n)
    first = pairer.stats["unpaired"]  # the first side frames come before any front frame (stale)
    assert pairer.stats["paired"] == n - first and first <= 3
    expected = [ramp(i) * 1000 for i in range(first, n)]
    assert pairer.lag_p50_ms() == pytest.approx(np.percentile(expected, 50), abs=0.5)
    assert pairer.lag_p95_ms() == pytest.approx(np.percentile(expected, 95), abs=0.5)
    assert Pairer().lag_p50_ms() is None and Pairer().lag_p95_ms() is None


def test_reset_clears_stats_and_queues():
    pairer = Pairer()
    _run_lagged(pairer, 0.006, n=20)
    pairer.add_side(_pf("side", 200.0), now=200.0)
    pairer.add_front(_pf("front", 200.0), now=200.0)
    pairer.reset()
    assert pairer.stats == Pairer().stats
    assert not pairer._side and not pairer._front
    assert pairer.lag_p50_ms() is None and pairer.pair_rate() == 0.0


def test_a_front_stream_that_goes_stale_while_the_wait_expires_is_stale():
    pairer = Pairer()
    pairer.add_front(_pf("front", 99.0), now=99.0)
    pairer.add_side(_pf("side", 99.2), now=99.2)
    assert pairer.ready(99.3) == []  # not stale yet (0.3 s), still waiting
    (pair,) = pairer.ready(100.0)  # the wait has expired and nothing came for more than 0.5 s
    assert pair.front is None
    s = pairer.stats
    assert (s["unpaired"], s["stale"], s["timeout"], s["no_match"]) == (1, 1, 0, 0)
