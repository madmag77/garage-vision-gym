import pytest

from gymvision.live.detrate import DetRateController


def _windows(ctrl, n_windows, age_ms, dropped_per_window=0):
    for _ in range(n_windows):
        for i in range(ctrl.window):
            ctrl.update(age_ms, dropped_per_window if i == 0 else 0)
    return ctrl.n


def test_fast_frames_keep_the_detector_every_5_frames():
    assert _windows(DetRateController(), 10, 20.0) == 5


def test_sustained_lateness_backs_off_5_7_10_and_stops_at_10():
    ctrl = DetRateController()
    assert _windows(ctrl, 1, 120.0) == 5  # one late window is not enough
    assert _windows(ctrl, 1, 120.0) == 7
    assert _windows(ctrl, 2, 120.0) == 10
    assert _windows(ctrl, 6, 120.0) == 10


def test_a_late_window_between_calm_ones_does_not_back_off():
    ctrl = DetRateController()
    for _ in range(5):
        _windows(ctrl, 1, 120.0)
        _windows(ctrl, 1, 20.0)
    assert ctrl.n == 5 and ctrl.changes == 0


def test_a_single_dropped_frame_does_not_back_off():
    assert _windows(DetRateController(), 10, 20.0, dropped_per_window=1) == 5


def test_sustained_drops_back_off_even_when_ages_are_fine():
    assert _windows(DetRateController(), 2, 20.0, dropped_per_window=5) == 7  # > max_drops (3) in 2 windows running


def test_calm_windows_bring_it_back_one_step_at_a_time():
    ctrl = DetRateController()
    _windows(ctrl, 4, 120.0)
    assert ctrl.n == 10
    assert _windows(ctrl, 2, 20.0) == 10  # two calm windows are not enough
    assert _windows(ctrl, 1, 20.0) == 9
    assert _windows(ctrl, 12, 20.0) == 5


def test_between_the_thresholds_it_holds():
    ctrl = DetRateController()
    _windows(ctrl, 2, 120.0)
    assert _windows(ctrl, 10, 75.0) == 7
    assert ctrl.changes == 1


@pytest.mark.parametrize(
    "kwargs",
    [
        {"n_min": 0},
        {"n_min": 5, "n_max": 4},
        {"up_ms": 60.0, "down_ms": 60.0},
        {"window": 0},
        {"late_windows": 0},
        {"max_drops": -1},
    ],
)
def test_bad_settings_are_rejected(kwargs):
    with pytest.raises(ValueError):
        DetRateController(**kwargs)


def test_frames_without_an_age_are_no_data_and_keep_the_streaks():
    nan = float("nan")
    ctrl = DetRateController()
    _windows(ctrl, 1, 120.0)
    _windows(ctrl, 1, nan)  # e.g. frames with no capture time
    assert _windows(ctrl, 1, 120.0) == 7  # the late streak survived
    _windows(ctrl, 2, 20.0)
    _windows(ctrl, 1, nan)
    assert _windows(ctrl, 1, 20.0) == 6  # and the calm one
    late = DetRateController()
    for _ in range(2 * late.window):  # NaN mixed into a late window does not hide it
        late.update(nan)
        late.update(120.0)
    assert late.n == 7
