import numpy as np
import pytest

from gymvision.geometry import angle_deg


def test_right_angle():
    assert float(angle_deg([0, 1], [0, 0], [1, 0])) == pytest.approx(90.0)


def test_straight_limb_is_180():
    assert float(angle_deg([0, -1], [0, 0], [0, 1])) == pytest.approx(180.0)


def test_vectorised_over_frames():
    a = np.array([[0.0, 1.0], [1.0, 1.0]])
    b = np.zeros((2, 2))
    c = np.array([[1.0, 0.0], [1.0, 0.0]])
    np.testing.assert_allclose(angle_deg(a, b, c), [90.0, 45.0])


def test_degenerate_or_missing_points_give_nan():
    assert np.isnan(angle_deg([0, 0], [0, 0], [1, 0]))
    assert np.isnan(angle_deg([np.nan, 0], [0, 0], [1, 0]))
