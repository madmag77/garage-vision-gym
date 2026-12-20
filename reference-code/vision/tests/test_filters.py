import math

import numpy as np
import pytest

from gymvision.filters import OneEuroFilter, smooth_signal

FPS = 30.0


def test_first_sample_passes_through():
    assert OneEuroFilter()(0.0, 5.0) == 5.0


def test_constant_input_stays_constant():
    f = OneEuroFilter(min_cutoff=1.0, beta=0.01)
    out = [f(i / FPS, 7.0) for i in range(60)]
    assert out == pytest.approx([7.0] * 60)


def test_reduces_jitter():
    rng = np.random.default_rng(0)
    t = np.arange(300) / FPS
    x = 100.0 + rng.normal(0.0, 2.0, 300)
    y = smooth_signal(t, x, min_cutoff=1.0, beta=0.0)
    assert np.std(y[30:]) < 0.5 * np.std(x[30:])


def test_follows_a_step():
    t = np.arange(90) / FPS
    x = np.where(t < 1.0, 0.0, 100.0)
    y = smooth_signal(t, x, min_cutoff=1.0, beta=0.0)
    assert y[-1] == pytest.approx(100.0, abs=1.0)


def test_nan_is_skipped_without_disturbing_state():
    f = OneEuroFilter(min_cutoff=1.0, beta=0.0)
    f(0.0, 10.0)
    assert math.isnan(f(1 / FPS, math.nan))
    assert f(2 / FPS, 10.0) == pytest.approx(10.0)


def test_rejects_non_positive_cutoff():
    with pytest.raises(ValueError):
        OneEuroFilter(min_cutoff=0.0)


def test_nan_sample_is_the_same_as_a_missing_sample():
    with_nan = OneEuroFilter(min_cutoff=1.0, beta=0.1)
    fresh = OneEuroFilter(min_cutoff=1.0, beta=0.1)
    out = [with_nan(t, x) for t, x in [(0.0, 0.0), (1 / FPS, math.nan), (2 / FPS, 10.0), (3 / FPS, 12.0)]]
    expected = [fresh(t, x) for t, x in [(0.0, 0.0), (2 / FPS, 10.0), (3 / FPS, 12.0)]]
    assert math.isnan(out[1])
    assert [out[0], out[2], out[3]] == expected


def test_duplicated_timestamp_is_harmless():
    f = OneEuroFilter(min_cutoff=1.0, beta=0.1)
    out = [f(t, x) for t, x in [(0.0, 0.0), (1 / FPS, 5.0), (1 / FPS, 6.0), (2 / FPS, 7.0)]]
    assert all(math.isfinite(y) for y in out)


def test_beta_reduces_lag_on_a_ramp():
    t = np.arange(60) / FPS
    x = 100.0 * t  # 100 units per second
    slow = smooth_signal(t, x, min_cutoff=1.0, beta=0.0)
    fast = smooth_signal(t, x, min_cutoff=1.0, beta=0.5)
    assert x[-1] - fast[-1] < 0.5 * (x[-1] - slow[-1])


def test_smooth_signal_rejects_length_mismatch():
    with pytest.raises(ValueError):
        smooth_signal(np.arange(3) / FPS, np.zeros(4), min_cutoff=1.0, beta=0.0)
