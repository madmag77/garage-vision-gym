import time

import pytest

from gymcapture.clock import MonoToRealtime, realtime_minus_monotonic_ns


def test_realtime_minus_monotonic_matches_the_clocks():
    assert realtime_minus_monotonic_ns() == pytest.approx(time.time_ns() - time.monotonic_ns(), abs=1_000_000)


def test_mono_to_realtime_refreshes_its_offset():
    mono = [0]
    offsets = iter([1000, 2000])
    to_rt = MonoToRealtime(refresh_s=1.0, monotonic_ns=lambda: mono[0], measure=lambda: next(offsets))
    assert to_rt(5) == 1005
    mono[0] = 500_000_000
    assert to_rt(5) == 1005  # within the refresh interval
    mono[0] = 1_500_000_000
    assert to_rt(5) == 2005  # chrony slewed the clock; picked up
