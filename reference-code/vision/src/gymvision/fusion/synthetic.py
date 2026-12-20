"""A virtual garage for tests and `gymvision live --simulate`: the two cameras placed as in the real layout (spec §2)
and a Halpe-26 skeleton squatting or curling on the lifting spot.

World frame: metres, origin on the floor at the spot (the middle of the bar), z up, y towards the stand wall (the front
camera; the lifter faces it), x along the bar towards the side camera, so the lifter's right side faces the side camera.
"""

from __future__ import annotations

import math

import numpy as np

from gymvision.fusion.camera import CameraModel, look_at
from gymvision.keypoints import KP, N_KEYPOINTS

PORTRAIT = (1080, 1920)
SHIN, THIGH, TORSO = 0.43, 0.45, 0.52
UPPER_ARM, FOREARM = 0.29, 0.27
LEG_X, SHOULDER_X = 0.15, 0.19
BAR_Y = 0.03  # mid-foot, in front of the ankle: where the bar stays
LEFT_SIDE = tuple(name for name in KP if name.startswith("left_"))  # the far side from the side camera (at +x)


def _K(f: float, size=PORTRAIT) -> np.ndarray:
    w, h = size
    return np.array([[f, 0.0, (w - 1) / 2], [0.0, f, (h - 1) / 2], [0.0, 0.0, 1.0]])


def side_camera() -> CameraModel:
    """C920-class webcam in portrait at the PC table: 2.75 m from the spot along the bar, lens 0.8 m high, level.
    f = 1372 px with slight barrel distortion: about 43 x 71 degrees."""
    R, t = look_at((2.75, 0.0, 0.8), (0.0, 0.0, 0.8))
    return CameraModel("side", _K(1372.0), [-0.03, 0.0, 0.0, 0.0, 0.0], R, t, PORTRAIT)


def front_camera() -> CameraModel:
    """Camera Module 3 Wide in portrait on the stand wall: 1.1 m in front of the spot, lens 0.95 m high, level.
    f = 860 px with barrel distortion (k1 -0.08, k2 0.01): about 66 x 102 degrees, like the real lens (67 x 102)."""
    R, t = look_at((0.0, 1.1, 0.95), (0.0, 0.0, 0.95))
    return CameraModel("front", _K(860.0), [-0.08, 0.01, 0.0, 0.0, 0.0], R, t, PORTRAIT)


def squat_pose(knee_deg: float) -> np.ndarray:
    """(26, 3) joints of a lifter on the spot facing +y with the bar on the back, at an interior knee angle of knee_deg
    (180 = standing). The shins lean forward by 0.3 x the knee bend and the torso leans just enough to keep the
    shoulders (the bar) over mid-foot, as in a real squat, so the bar does not drift. Hip, knee and ankle of a side lie
    in one plane, so the 3D knee angle is exactly knee_deg."""
    bend = 180.0 - knee_deg
    a = math.radians(0.3 * bend)  # shin lean
    phi = math.radians(-90.0 - 0.3 * bend - knee_deg)  # direction knee -> hip in the (y, z) plane, from +y
    ankle = np.array([0.0, 0.08])
    knee = ankle + SHIN * np.array([math.sin(a), math.cos(a)])
    hip = knee + THIGH * np.array([math.cos(phi), math.sin(phi)])
    lean = (BAR_Y - hip[0]) / TORSO  # sine of the torso lean that puts the shoulders over mid-foot
    up = np.array([lean, math.sqrt(1.0 - lean**2)])  # along the torso
    shoulder = hip + TORSO * up
    j = np.zeros((N_KEYPOINTS, 3))

    def put(name: str, x: float, yz: np.ndarray) -> None:
        j[KP[name]] = (x, yz[0], yz[1])

    for side, s in (("left", -1.0), ("right", 1.0)):
        put(f"{side}_ankle", s * LEG_X, ankle)
        put(f"{side}_knee", s * LEG_X, knee)
        put(f"{side}_hip", s * LEG_X, hip)
        put(f"{side}_shoulder", s * SHOULDER_X, shoulder)
        put(f"{side}_elbow", s * 0.32, shoulder + np.array([-0.15, -0.12]))
        put(f"{side}_wrist", s * 0.40, shoulder + np.array([-0.05, 0.03]))
        put(f"{side}_heel", s * LEG_X, ankle + np.array([-0.06, -0.06]))
        put(f"{side}_big_toe", s * (LEG_X + 0.02), ankle + np.array([0.16, -0.07]))
        put(f"{side}_small_toe", s * (LEG_X + 0.06), ankle + np.array([0.13, -0.07]))
        put(f"{side}_eye", s * 0.035, shoulder + 0.20 * up + np.array([0.09, 0.0]))
        put(f"{side}_ear", s * 0.08, shoulder + 0.18 * up)
    put("neck", 0.0, shoulder + 0.05 * up)
    put("head", 0.0, shoulder + 0.33 * up)
    put("nose", 0.0, shoulder + 0.17 * up + np.array([0.11, 0.0]))
    put("hip", 0.0, hip)
    return j


def curl_pose(left_deg: float, right_deg: float) -> np.ndarray:
    """(26, 3) joints of a lifter standing on the spot facing +y and curling: each upper arm hangs straight down from
    its shoulder and the forearm swings forward and up in the (y, z) plane to an interior elbow angle of left_deg /
    right_deg (180 = arm straight down)."""
    j = squat_pose(180.0)
    for side, deg in (("left", left_deg), ("right", right_deg)):
        elbow = j[KP[f"{side}_shoulder"]] + np.array([0.0, 0.0, -UPPER_ARM])
        a = math.radians(deg)
        j[KP[f"{side}_elbow"]] = elbow
        j[KP[f"{side}_wrist"]] = elbow + FOREARM * np.array([0.0, math.sin(a), math.cos(a)])
    return j


def observe(
    camera: CameraModel,
    joints: np.ndarray,
    conf: float = 0.9,
    noise_px: float = 0.0,
    rng: np.random.Generator | None = None,
    low: tuple[str, ...] = (),
    low_conf: float = 0.1,
) -> np.ndarray:
    """What pose would report for `joints` seen by `camera`: (26, 3) [u, v, conf] in pixels. Joints named in `low`
    (e.g. LEFT_SIDE, hidden behind the body from the side camera) get low_conf; joints outside the image or behind
    the camera get conf 0."""
    uv = camera.project(joints)
    if noise_px:
        uv = uv + (rng if rng is not None else np.random.default_rng(0)).normal(0.0, noise_px, uv.shape)
    c = np.full(N_KEYPOINTS, conf)
    for name in low:
        c[KP[name]] = low_conf
    w, h = camera.size
    with np.errstate(invalid="ignore"):
        outside = ~np.isfinite(uv).all(axis=1) | (uv[:, 0] < 0) | (uv[:, 0] >= w) | (uv[:, 1] < 0) | (uv[:, 1] >= h)
    c[outside] = 0.0
    return np.column_stack([uv, c])
