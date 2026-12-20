import numpy as np
import pytest

from gymvision.exercises import load_exercises
from gymvision.fusion.fuse import Fuser, KeypointFilter3D
from gymvision.fusion.synthetic import LEFT_SIDE, curl_pose, front_camera, observe, side_camera, squat_pose
from gymvision.keypoints import N_KEYPOINTS
from gymvision.live.counter import LiveCounter, RepCounted

from synthetic import alternating_profile, rep_profile

EX = load_exercises()
CAMERAS = {"side": side_camera(), "front": front_camera()}


def _squat_frames(reps=5, noise=1.5, seed=0, front_gap=None):
    """(t, side keypoints, front keypoints or None) per frame of a synthetic squat set seen by both cameras."""
    t, knee = rep_profile(reps, rest=175, far=80)
    rng = np.random.default_rng(seed)
    frames = []
    for ti, k in zip(t, knee):
        joints = squat_pose(float(k))
        side = observe(CAMERAS["side"], joints, noise_px=noise, rng=rng, low=LEFT_SIDE)
        front = observe(CAMERAS["front"], joints, noise_px=noise, rng=rng)
        if front_gap and front_gap[0] <= ti < front_gap[1]:
            front = None
        frames.append((float(ti), side, front))
    return frames


def _count(frames, exercise, use_3d=True, cameras=CAMERAS):
    fuser, counter = Fuser(cameras), LiveCounter(exercise)
    reps, sources = [], []
    for t, side, front in frames:
        fused = fuser.fuse(t, exercise.signal, use_3d, side, front, both_sides=exercise.sides == "each")
        sources.append(fused.sources)
        reps += [e for e in counter.update(t, fused.values, side, fused.sources) if isinstance(e, RepCounted)]
    return reps, sources


def test_a_squat_set_is_counted_from_3d():
    reps, _ = _count(_squat_frames(), EX["squat"])
    assert [e.count for e in reps] == [1, 2, 3, 4, 5]
    assert {e.source for e in reps} == {"3d"}
    assert {e.side for e in reps} == {"right"}  # the left side is hidden from the side camera, so not in 3D


def test_front_dropout_falls_back_to_the_side_view_without_losing_reps():
    reps, sources = _count(_squat_frames(front_gap=(4.0, 7.2)), EX["squat"])  # all of rep 2
    assert [e.count for e in reps] == [1, 2, 3, 4, 5]
    assert reps[1].source == "2d"
    assert sources[150]["right"] == "2d" and sources[300]["right"] == "3d"


def test_side_only_exercises_and_missing_calibration_use_2d():
    for use_3d, cameras in ((False, CAMERAS), (True, None)):
        reps, sources = _count(_squat_frames(reps=2), EX["squat"], use_3d=use_3d, cameras=cameras)
        assert len(reps) == 2
        assert {s["right"] for s in sources} == {"2d"}


def _curl_frames(front=True, noise=1.0, seed=0):
    """Alternating curls (left, right, ...: 4 each, then 9 s at rest) seen by both cameras. The far (left) arm is
    hidden behind the body from the side camera: pose reports it there with low confidence (observe's `low`)."""
    t, left, right = alternating_profile(4, rest=170, far=40, tail_seconds=9.0)
    rng = np.random.default_rng(seed)
    frames = []
    for ti, lv, rv in zip(t, left, right):
        joints = curl_pose(float(lv), float(rv))
        side = observe(CAMERAS["side"], joints, noise_px=noise, rng=rng, low=LEFT_SIDE)
        seen = observe(CAMERAS["front"], joints, noise_px=noise, rng=rng)
        frames.append((float(ti), side, seen if front else None))
    return frames


def test_alternating_curls_count_both_arms_from_3d():
    # the far arm counts because the front camera sees it; the side view's weak estimate gives only its depth
    reps, _ = _count(_curl_frames(), EX["curl"])
    assert [(e.side, e.count_by_side[e.side]) for e in reps] == [(s, n) for n in range(1, 5) for s in ("left", "right")]
    assert {e.source for e in reps} == {"3d"}


def test_alternating_curls_without_the_front_view_count_only_the_near_arm():
    reps, _ = _count(_curl_frames(front=False), EX["curl"])
    assert [(e.side, e.count_by_side[e.side]) for e in reps] == [("right", n) for n in range(1, 5)]
    assert {e.source for e in reps} == {"2d"}


def test_fused_knee_angle_matches_the_truth_on_a_held_pose():
    fuser = Fuser(CAMERAS)
    rng = np.random.default_rng(3)
    joints = squat_pose(100.0)
    for i in range(30):
        side = observe(CAMERAS["side"], joints, noise_px=1.5, rng=rng, low=LEFT_SIDE)
        front = observe(CAMERAS["front"], joints, noise_px=1.5, rng=rng)
        fused = fuser.fuse(i / 30, "knee_angle", True, side, front)
    assert fused.values["right"][0] == pytest.approx(100.0, abs=1.0)
    assert fused.kps3d.shape == (N_KEYPOINTS, 4)


def test_keypoint_filter_smooths_a_still_point_and_passes_missing_joints():
    rng = np.random.default_rng(0)
    filt = KeypointFilter3D()
    raw, out = [], []
    for i in range(300):
        kps = np.zeros((N_KEYPOINTS, 4))
        kps[:, 3] = 0.9
        kps[0, :3] = rng.normal(0.0, 0.01, 3)
        kps[1, :3] = np.nan
        raw.append(kps[0, 0])
        res = filt(i / 30, kps)
        out.append(res[0, 0])
        assert np.isnan(res[1, :3]).all() and res[1, 3] == 0.9
    assert np.std(out[30:]) < 0.6 * np.std(raw[30:])


def test_keypoint_filter_restarts_a_joint_after_a_long_gap():
    filt = KeypointFilter3D(reset_seconds=0.5)
    kps = np.zeros((N_KEYPOINTS, 4))
    filt(0.0, kps)
    kps[:, :3] = 1.0
    assert filt(2.0, kps)[0, 0] == 1.0  # not gliding in from 0
