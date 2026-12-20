import numpy as np
import pytest

from gymvision.fusion.camera import field_of_view, look_at
from gymvision.fusion.synthetic import LEFT_SIDE, curl_pose, front_camera, observe, side_camera, squat_pose
from gymvision.geometry import angle_deg
from gymvision.keypoints import KP


def test_look_at_makes_a_level_camera():
    R, t = look_at((0.0, 1.1, 0.95), (0.0, 0.0, 0.95))
    np.testing.assert_allclose(R, [[-1, 0, 0], [0, 0, -1], [0, -1, 0]], atol=1e-12)  # x right, y down, z forward
    np.testing.assert_allclose(-R.T @ t, [0.0, 1.1, 0.95])


@pytest.mark.parametrize(("camera", "expected"), [(side_camera, (43.0, 70.0)), (front_camera, (67.0, 102.0))])
def test_virtual_cameras_have_the_real_fields_of_view(camera, expected):
    horizontal, vertical = field_of_view(camera())
    assert horizontal == pytest.approx(expected[0], abs=2.0)
    assert vertical == pytest.approx(expected[1], abs=2.0)


@pytest.mark.parametrize("camera", [side_camera, front_camera])
def test_normalize_undoes_project_even_in_the_corners(camera):
    cam = camera()
    X = np.array([[0.0, 0.0, 1.0], [0.3, 0.2, 0.1], [-0.4, 0.3, 1.9], [0.1, -0.3, 0.0]])
    Xc = cam.to_camera(X)
    np.testing.assert_allclose(cam.normalize(cam.project(X)), Xc[:, :2] / Xc[:, 2:], atol=1e-7)


def test_points_behind_a_camera_project_to_nan():
    assert np.isnan(front_camera().project(np.array([[0.0, 2.0, 1.0]]))).all()


@pytest.mark.parametrize("knee", [178.0, 120.0, 80.0])
def test_squat_pose_has_the_knee_angle_and_stands_on_the_floor(knee):
    j = squat_pose(knee)
    for side in ("left", "right"):
        hip, kn, ankle = (j[KP[f"{side}_{p}"]] for p in ("hip", "knee", "ankle"))
        assert float(angle_deg(hip, kn, ankle)) == pytest.approx(knee, abs=1e-6)
    assert j[:, 2].min() == pytest.approx(0.01, abs=0.005)  # toes on the floor
    assert j[KP["head"], 2] > j[KP["right_shoulder"], 2] > j[KP["right_hip"], 2]


@pytest.mark.parametrize("knee", [178.0, 80.0])
def test_the_whole_lifter_is_in_view_of_both_cameras(knee):
    for cam in (side_camera(), front_camera()):
        assert (observe(cam, squat_pose(knee))[:, 2] == 0.9).all()


def test_observe_marks_hidden_joints():
    obs = observe(side_camera(), squat_pose(150.0), low=LEFT_SIDE)
    assert obs[KP["left_knee"], 2] == 0.1 and obs[KP["right_knee"], 2] == 0.9


@pytest.mark.parametrize(("left", "right"), [(170.0, 40.0), (90.0, 170.0)])
def test_curl_pose_has_the_elbow_angles_and_stays_in_view(left, right):
    j = curl_pose(left, right)
    for side, deg in (("left", left), ("right", right)):
        shoulder, elbow, wrist = (j[KP[f"{side}_{p}"]] for p in ("shoulder", "elbow", "wrist"))
        assert float(angle_deg(shoulder, elbow, wrist)) == pytest.approx(deg, abs=1e-6)
    for cam in (side_camera(), front_camera()):
        assert (observe(cam, j)[:, 2] == 0.9).all()
