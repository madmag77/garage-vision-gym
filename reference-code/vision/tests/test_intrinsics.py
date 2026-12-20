import numpy as np
import pytest

from gymvision.calib.board import BoardSpec, render_board
from gymvision.calib.intrinsics import Intrinsics, calibrate_intrinsics, check_intrinsics, detect_charuco
from gymvision.fusion.camera import CameraModel
from gymvision.fusion.synthetic import front_camera, side_camera

from synthetic_calib import board_views


def test_side_camera_intrinsics_from_synthetic_views():
    cam = side_camera()
    intr = calibrate_intrinsics("side", board_views(cam), BoardSpec(), cam.size)
    assert intr.rms_px < 0.35
    assert intr.K[0, 0] == pytest.approx(1372.0, rel=0.01)
    assert len(intr.dist) == 5
    assert _lens_error_px(cam, intr) < 2.0
    assert check_intrinsics(intr) == []


def _lens_error_px(true_cam, intr):
    """p95 pixel error of a fitted lens model over the whole frame, up to a rotation of the camera: the rays it gives
    for a grid of pixels against the true rays, after the best rotation (which the camera-position calibration
    absorbs, together with a slightly shifted principal point)."""
    uv = np.stack(np.meshgrid(np.linspace(100, 980, 9), np.linspace(100, 1820, 15)), -1).reshape(-1, 2)
    fitted = CameraModel("fit", intr.K, intr.dist, true_cam.R, true_cam.t, true_cam.size)
    true_rays, fit_rays = (np.column_stack([c.normalize(uv), np.ones(len(uv))]) for c in (true_cam, fitted))
    true_rays, fit_rays = (r / np.linalg.norm(r, axis=1, keepdims=True) for r in (true_rays, fit_rays))
    u, _, vt = np.linalg.svd(fit_rays.T @ true_rays)
    rot = vt.T @ np.diag([1.0, 1.0, np.sign(np.linalg.det(vt.T @ u.T))]) @ u.T
    cos = np.clip(np.sum((fit_rays @ rot.T) * true_rays, axis=1), -1.0, 1.0)
    return float(np.percentile(np.arccos(cos) * true_cam.K[0, 0], 95))


def test_wide_front_camera_with_the_rational_model_fits_the_lens_within_two_pixels():
    cam = front_camera()
    intr = calibrate_intrinsics("front", board_views(cam), BoardSpec(), cam.size, model="rational")
    assert intr.rms_px < 0.35 and len(intr.dist) == 8  # OpenCV 5 returns 14 coefficients; we keep the model's 8
    assert _lens_error_px(cam, intr) < 2.0


def test_a_lazy_session_fails_the_quality_gate():
    cam = side_camera()
    middle = [d for d in board_views(cam) if np.all(np.abs(d.corners.mean(axis=0) - (540, 960)) < (250, 450))]
    intr = calibrate_intrinsics("side", middle, BoardSpec(), cam.size)
    problems = check_intrinsics(intr)
    assert any("board views" in p for p in problems)
    assert any("of the image" in p for p in problems)


def test_too_few_views_is_an_error():
    cam = side_camera()
    with pytest.raises(ValueError, match="usable board views"):
        calibrate_intrinsics("side", board_views(cam)[:3], BoardSpec(), cam.size)


def test_detect_charuco_on_a_rendered_board_and_on_nothing():
    spec = BoardSpec()
    found = detect_charuco(render_board(spec, px_per_square=120), spec)
    assert sorted(found.ids.tolist()) == list(range(spec.n_corners))  # 15 on the A4 board
    assert found.corners.shape == (spec.n_corners, 2)
    assert detect_charuco(np.full((480, 640, 3), 255, np.uint8), spec) is None


def test_intrinsics_json_round_trip(tmp_path):
    cam = side_camera()
    intr = calibrate_intrinsics("side", board_views(cam), BoardSpec(), cam.size)
    intr.save(tmp_path / "side.json")
    back = Intrinsics.load(tmp_path / "side.json")
    assert back.camera == "side" and back.size == cam.size and back.views == intr.views
    np.testing.assert_allclose(back.K, intr.K)
    np.testing.assert_allclose(back.dist, intr.dist)
