import numpy as np

from gymvision.fusion.synthetic import LEFT_SIDE, front_camera, observe, side_camera, squat_pose
from gymvision.fusion.triangulate import triangulate
from gymvision.keypoints import KP

CAMS = [side_camera(), front_camera()]


def _views(joints, noise=0.0, seed=0, side_low=()):
    rng = np.random.default_rng(seed)
    return [
        observe(CAMS[0], joints, noise_px=noise, rng=rng, low=side_low),
        observe(CAMS[1], joints, noise_px=noise, rng=rng),
    ]


def test_noise_free_views_give_the_joints_back():
    joints = squat_pose(100.0)
    X = triangulate(CAMS, _views(joints))
    np.testing.assert_allclose(X[:, :3], joints, atol=1e-4)
    np.testing.assert_allclose(X[:, 3], 0.9)


def test_noisy_views_are_within_a_centimetre():
    errors = []
    for seed in range(10):
        joints = squat_pose(90.0 + 8.0 * seed)
        X = triangulate(CAMS, _views(joints, noise=1.5, seed=seed))
        errors.append(np.linalg.norm(X[:, :3] - joints, axis=1))
    errors = np.concatenate(errors)
    assert np.median(errors) < 0.01
    assert errors.max() < 0.04


def test_a_joint_seen_well_by_only_one_camera_is_nan():
    X = triangulate(CAMS, _views(squat_pose(120.0), side_low=LEFT_SIDE))  # far side hidden from the side camera
    left = [KP[n] for n in LEFT_SIDE]
    right = [KP[n.replace("left_", "right_")] for n in LEFT_SIDE]
    assert np.isnan(X[left]).all()
    assert np.isfinite(X[right]).all()


def test_a_left_right_swap_in_the_front_view_is_corrected():
    # with the cameras ~90 degrees apart a swapped knee moves along the side camera's line of sight: it reprojects
    # within the 20 px gate (10-16 px), so the gate alone would accept it at the wrong depth
    joints = squat_pose(120.0)
    views = _views(joints, noise=1.0)
    left, right = KP["left_knee"], KP["right_knee"]
    views[1][[left, right]] = views[1][[right, left]]  # the front view mixes up the knees
    X = triangulate(CAMS, views)
    np.testing.assert_allclose(X[[left, right], :3], joints[[left, right]], atol=0.01)


def test_a_front_view_with_every_side_swapped_is_corrected():
    from gymvision.fusion.triangulate import SWAP

    joints = squat_pose(100.0)
    views = _views(joints, noise=1.0)
    views[1] = views[1][SWAP]  # the pose model saw the lifter the wrong way round
    X = triangulate(CAMS, views)
    np.testing.assert_allclose(X[:, :3], joints, atol=0.02)


def test_views_that_truly_disagree_are_rejected():
    views = _views(squat_pose(120.0))
    views[1][KP["right_knee"], 1] -= 60.0  # the front view puts the knee 60 px too high: no assignment fits
    X = triangulate(CAMS, views)
    assert np.isnan(X[KP["right_knee"]]).all()
    assert np.isfinite(X[KP["left_knee"]]).all()


def test_a_joint_seen_weakly_by_one_camera_is_assisted_when_asked():
    joints = squat_pose(120.0)
    views = _views(joints, side_low=LEFT_SIDE)  # far side: conf 0.1 in the side view, 0.9 in the front view
    X = triangulate(CAMS, views, assist_conf=0.05)
    left = [KP[n] for n in LEFT_SIDE]
    np.testing.assert_allclose(X[left, :3], joints[left], atol=1e-3)
    np.testing.assert_allclose(X[left, 3], 0.9)  # the confidence of the view that saw it well
    views[0][KP["left_wrist"], 1] -= 100.0  # a weak guess somewhere else fails the gate
    assert np.isnan(triangulate(CAMS, views, assist_conf=0.05)[KP["left_wrist"]]).all()


def test_the_more_confident_view_pulls_harder():
    joints = squat_pose(150.0)
    views = _views(joints)
    k = KP["right_knee"]
    views[1][k, 1] += 12.0  # the front view is 12 px off vertically, which the side camera also sees
    views[1][k, 2] = 0.35
    X = triangulate(CAMS, views)[k, :3]
    err_side = np.linalg.norm(CAMS[0].project(X[None])[0] - views[0][k, :2])
    err_front = np.linalg.norm(CAMS[1].project(X[None])[0] - views[1][k, :2])
    assert err_side < err_front
    assert triangulate(CAMS, views)[k, 3] == 0.35  # the weakest view's confidence


def _right_angle_errors(noise: float, swap_margin_px: float, frames: int = 400) -> np.ndarray:
    """Per-frame errors (degrees) of the near (right) side's 3D knee and hip angles, far side weak in the side view."""
    from gymvision.signals import side_values

    rng = np.random.default_rng(3)
    errors = []
    for _ in range(frames):
        joints = squat_pose(rng.uniform(80.0, 178.0))
        views = [
            observe(CAMS[0], joints, noise_px=noise, rng=rng, low=LEFT_SIDE),
            observe(CAMS[1], joints, noise_px=noise, rng=rng),
        ]
        X = triangulate(CAMS, views, swap_margin_px=swap_margin_px)
        truth = np.column_stack([joints, np.ones(len(joints))])
        for signal in ("knee_angle", "hip_angle"):
            value, conf = side_values(X, signal)["right"]
            if conf >= 0.3:
                errors.append(abs(value - side_values(truth, signal)["right"][0]))
    return np.array(errors)


def test_noise_does_not_swap_a_near_joint_with_the_fronts_far_one():
    # the usual `sides: either` frame: the far side is weak in the side view, so the far joints are NaN. Both labellings
    # of a pair then cost about the same and an 8 px margin flips on noise, pairing the near hip with the front's far
    # hip (angles up to 60 degrees off). With the swap check off entirely the near angles stay within ~17 degrees.
    for noise in (5.0, 8.0):
        checked = _right_angle_errors(noise, swap_margin_px=8.0)
        unchecked = _right_angle_errors(noise, swap_margin_px=1e9)
        assert (checked > 15.0).sum() <= (unchecked > 15.0).sum(), noise
        assert checked.max() <= max(unchecked.max(), 20.0), noise


def test_a_nan_pixel_with_a_confidence_drops_that_view_for_that_joint():
    from gymvision.fusion.camera import CameraModel, look_at

    R, t = look_at((-2.0, 1.8, 1.2), (0.0, 0.0, 0.8))
    third = CameraModel("third", side_camera().K, [0.0] * 5, R, t, (1080, 1920))
    joints = squat_pose(120.0)
    views = [*_views(joints), observe(third, joints)]
    k = KP["right_knee"]
    views[1][k, :2] = np.nan  # the front view has a confidence for the knee but no position
    X = triangulate([*CAMS, third], views)
    np.testing.assert_allclose(X[k, :3], joints[k], atol=1e-3)  # from the two views that placed it
    assert np.isnan(triangulate(CAMS, views[:2])[k]).all()  # one view left: not triangulated


def test_a_joint_confident_in_only_the_side_view_raises_no_warning_and_is_nan(monkeypatch):
    import warnings

    from gymvision.fusion.camera import CameraModel, look_at

    K = np.array([[1422.1, 0, 948.35], [0, 1420.8, 560.70], [0, 0, 1]])
    side = CameraModel("side", K, np.zeros(5), [[1, 0, 0], [0, 0, -1], [0, 1, 0]], np.zeros(3), (1920, 1080))
    R, t = look_at((0.0, 3.5, 0.0), (0.0, 0.0, 0.0))
    front = CameraModel("front", K, np.zeros(5), R, t, (1920, 1080))
    views = [np.full((26, 3), np.nan), np.full((26, 3), np.nan)]
    views[0][5] = (1091.8, 1055.1, 0.517)
    views[1][5] = (900.0, 500.0, 0.295)  # below min_conf 0.3
    seen = []
    to_camera = CameraModel.to_camera

    def spy(self, X):  # the overflow only warns on some BLAS builds; what is fed to the camera is checked directly
        seen.append(np.abs(np.asarray(X, dtype=float)).max())
        return to_camera(self, X)

    monkeypatch.setattr(CameraModel, "to_camera", spy)
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        X = triangulate([side, front], views)
    assert np.isnan(X[5]).all()
    assert seen and max(seen) < 1e6  # a point at infinity (w = 0) must not reach the camera as +-1.8e308
