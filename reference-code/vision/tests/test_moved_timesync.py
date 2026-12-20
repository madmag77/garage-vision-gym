import cv2
import numpy as np
import pytest

from gymvision.calib.moved import check_camera_moved
from gymvision.calib.timesync import estimate_time_offset


def _scene(seed=0, size=(960, 540)):
    rng = np.random.default_rng(seed)
    img = rng.integers(0, 255, size, dtype=np.uint8)
    return cv2.GaussianBlur(img, (5, 5), 0)


def _shift(img, dx, dy=0.0):
    return cv2.warpAffine(img, np.float32([[1, 0, dx], [0, 1, dy]]), img.shape[::-1], borderMode=cv2.BORDER_REFLECT)


def test_the_same_view_has_not_moved():
    ref = _scene()
    noisy = np.clip(ref + np.random.default_rng(1).normal(0, 3, ref.shape), 0, 255).astype(np.uint8)
    check = check_camera_moved(ref, noisy)
    assert check.moved is False and check.shift_px < 1.0


def test_a_bumped_camera_has_moved():
    check = check_camera_moved(_scene(), _shift(_scene(), 6.0, 2.0))
    assert check.moved is True
    assert check.shift_px == pytest.approx(np.hypot(6.0, 2.0), abs=0.7)


def _zoom(img, scale):
    h, w = img.shape
    M = cv2.getRotationMatrix2D((w / 2, h / 2), 0.0, scale)
    return cv2.warpAffine(img, M, (w, h), borderMode=cv2.BORDER_REFLECT)


def test_a_camera_pushed_along_its_axis_has_moved():
    # a 3% scale change (a camera ~8 cm closer) leaves the centre where it was but moves the corners
    ref = _scene()
    check = check_camera_moved(ref, _zoom(ref, 1.03))
    corner = np.hypot(540 / 2, 960 / 2)
    assert check.moved is True
    assert check.shift_px == pytest.approx(0.03 * corner, abs=1.5)
    assert check_camera_moved(ref, _zoom(ref, 1.002)).moved is False  # corners ~1 px: noise


def test_a_reference_of_another_resolution_is_an_error_not_a_move():
    ref = _scene()
    with pytest.raises(ValueError, match="resolution"):
        check_camera_moved(ref, cv2.resize(ref, (270, 480)))


def test_a_featureless_view_cannot_tell():
    blank = np.full((960, 540), 128, np.uint8)
    assert check_camera_moved(blank, blank).moved is None


def _waving(t):
    return np.sin(2 * np.pi * 0.7 * t) + 0.5 * np.sin(2 * np.pi * 1.9 * t + 1.0) + 0.3 * np.sin(2 * np.pi * 0.31 * t)


def test_time_offset_between_two_cameras_is_found_to_two_milliseconds():
    rng = np.random.default_rng(0)
    t_side = np.arange(0.0, 20.0, 1 / 30)
    true_front = np.arange(0.013, 20.0, 1 / 30)  # the front camera's own frame times
    t_front = true_front - 0.023  # its stamps are 23 ms early
    y_side = _waving(t_side) + rng.normal(0, 0.01, len(t_side))
    y_front = 3.0 * _waving(true_front) + 5.0 + rng.normal(0, 0.03, len(true_front))  # other units and offset
    y_front[100:110] = np.nan  # a dropout
    offset, corr = estimate_time_offset(t_side, y_side, t_front, y_front)
    assert offset == pytest.approx(0.023, abs=0.002)  # add to the front stamps
    assert corr > 0.9


def _offset_tracks(front_early_s):
    """Side and front tracks of one wave; the front's stamps are front_early_s early (negative: late)."""
    t_side = np.arange(0.0, 20.0, 1 / 30)
    true_front = np.arange(0.013, 20.0, 1 / 30)
    return t_side, _waving(t_side), true_front - front_early_s, 2.0 * _waving(true_front) + 1.0


@pytest.mark.parametrize("early", [-0.023, -0.1234, -0.24])
def test_a_front_camera_stamping_late_gets_a_negative_offset(early):
    offset, corr = estimate_time_offset(*_offset_tracks(early))
    assert offset == pytest.approx(early, abs=0.002)
    assert corr > 0.9


@pytest.mark.parametrize("early", [0.26, -0.26, 0.30, -0.30])
def test_an_offset_beyond_the_search_window_is_an_error_not_the_window_edge(early):
    # the correlation still peaks high (0.99) at the window's edge, so a clamped -0.25 s would look trustworthy
    with pytest.raises(ValueError, match="search window"):
        estimate_time_offset(*_offset_tracks(early), max_offset_s=0.25)


def test_time_offset_needs_enough_overlap():
    t = np.arange(0.0, 0.3, 1 / 30)
    with pytest.raises(ValueError, match="overlap"):
        estimate_time_offset(t, np.sin(t), t, np.sin(t))
