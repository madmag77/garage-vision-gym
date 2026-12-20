import json
from datetime import UTC, datetime

import cv2
import numpy as np
import pytest

from gymvision.calib.board import BoardSpec
from gymvision.calib.extrinsics import Extrinsics, calibrate_extrinsics, check_extrinsics
from gymvision.calib.intrinsics import Intrinsics
from gymvision.calib.store import activate, build_calibration, load_active, load_calibration
from gymvision.fusion.synthetic import front_camera, observe, side_camera, squat_pose
from gymvision.fusion.triangulate import triangulate

from synthetic_calib import stereo_views

SIDE, FRONT = side_camera(), front_camera()
NOW = datetime(2026, 11, 20, 18, 3, 11, tzinfo=UTC)


def _intr(cam, model):
    return Intrinsics(cam.name, cam.K, cam.dist, cam.size, 0.2, 24, 0.9, model)


def _true_extrinsics():
    R = FRONT.R @ SIDE.R.T
    return R, FRONT.t - R @ SIDE.t


def _calibration(rms=0.4, pairs=15, side_intr=None):
    R, t = _true_extrinsics()
    return build_calibration(
        side_intr or _intr(SIDE, "standard"), _intr(FRONT, "rational"), Extrinsics(R, t, rms, pairs), BoardSpec(),
        created_at=NOW,
    )  # fmt: skip


def test_extrinsics_recover_the_front_camera_position():
    views = stereo_views(SIDE, FRONT)
    ext = calibrate_extrinsics(_intr(SIDE, "standard"), _intr(FRONT, "rational"), views, BoardSpec())
    R, t = _true_extrinsics()
    angle = np.degrees(np.linalg.norm(cv2.Rodrigues(ext.R @ R.T)[0]))
    assert angle < 0.3
    assert np.linalg.norm(ext.t - t) < 0.01
    assert ext.rms_px < 0.6 and ext.pairs >= 8
    assert check_extrinsics(ext) == []


def test_extrinsics_quality_gate():
    R, t = _true_extrinsics()
    problems = check_extrinsics(Extrinsics(R, t, 2.5, 4))
    assert any("reprojection" in p for p in problems) and any("pairs" in p for p in problems)


def test_calibrated_cameras_triangulate_in_a_levelled_frame():
    cams = _calibration().cameras()
    joints = squat_pose(178.0)
    X = triangulate([cams["side"], cams["front"]], [observe(SIDE, joints), observe(FRONT, joints)])
    # the levelled frame is the side camera's: z is height above the side camera's lens (0.8 m)
    np.testing.assert_allclose(X[:, 2] + 0.8, joints[:, 2], atol=1e-3)


def test_json_round_trip_and_m3_columns(tmp_path):
    cal = _calibration()
    path = cal.save(tmp_path)
    assert path.name == "calibration-20261120T180311000Z.json"  # to the millisecond
    d = json.loads(path.read_text())
    assert {"created_at", "intrinsics", "extrinsics", "reprojection_error"} <= set(d)
    assert d["created_at"] == "2026-11-20T18:03:11.000Z"
    assert d["extrinsics"]["time_offset_s"] == {"side": 0.0, "front": 0.0}
    back = load_calibration(path)
    assert back.id == cal.id and back.passed
    for name in ("side", "front"):
        np.testing.assert_allclose(back.cameras()[name].R, cal.cameras()[name].R)
    with pytest.raises(FileExistsError):
        cal.save(tmp_path)


def test_activate_refuses_a_failed_calibration_unless_forced(tmp_path):
    bad = _calibration(rms=3.0)
    assert not bad.passed
    path = bad.save(tmp_path)
    with pytest.raises(ValueError, match="quality gate"):
        activate(tmp_path, path)
    assert load_active(tmp_path) is None
    activate(tmp_path, path, force=True)
    assert load_active(tmp_path).id == bad.id


def test_a_new_time_offset_is_a_new_version():
    cal = _calibration()
    later = cal.with_time_offset("front", 0.012, now=datetime(2026, 11, 20, 18, 30, tzinfo=UTC))
    assert later.id == "20261120T183000000Z" and later.time_offset_s["front"] == 0.012
    assert cal.time_offset_s["front"] == 0.0


def test_a_new_version_in_the_same_millisecond_still_gets_a_new_file(tmp_path):
    cal = _calibration()
    cal.save(tmp_path)
    same = cal.with_time_offset("front", 0.012, now=NOW)  # e.g. timesync right after extrinsics
    assert same.id == "20261120T180311001Z" and same.created_at == "2026-11-20T18:03:11.001Z"
    assert same.save(tmp_path) != cal.path_in(tmp_path)
