"""A squat's feet stay where they are (planted_feet): once the side camera saw black trousers and dark shoes on
a black floor. Going down, the ankles' confidence fell from 0.6-0.7 to 0.2-0.3 and their positions jumped, the knee
angle with them (28 to 150 deg between frames): a real squat was rejected (short_phase) and others read 21 or 92 deg
deep. An ankle not seen well is taken where it was last seen well."""

import dataclasses
from importlib import resources

import numpy as np
import pytest

from gymvision.exercises import load_exercises
from gymvision.fusion.synthetic import front_camera, side_camera
from gymvision.keypoints import KP
from gymvision.live.coordinator import Coordinator
from gymvision.live.events import ListSink
from gymvision.live.feet import PlantedFeet
from gymvision.live.simulate import simulated_pose_frames

EX = load_exercises()
SQUAT = EX["squat"]
ANKLE, HIP, KNEE, SHOULDER = (KP[f"right_{j}"] for j in ("ankle", "hip", "knee", "shoulder"))


def _person(ankle=(500.0, 900.0), conf=0.7, hip_x=500.0):
    k = np.zeros((26, 3))
    k[SHOULDER], k[HIP], k[KNEE] = (hip_x, 300, 0.7), (hip_x, 500, 0.7), (hip_x, 700, 0.7)
    k[ANKLE] = (*ankle, conf)
    return k


def _seen(feet, seconds=1.0, **kwargs):
    for i in range(int(seconds * 30)):
        feet.hold(i / 30, _person(**kwargs))
    return seconds


def test_an_ankle_not_seen_well_stays_where_it_was_seen():
    feet = PlantedFeet()
    t = _seen(feet)
    held = feet.hold(t, _person(ankle=(800.0, 600.0), conf=0.31))
    assert held[ANKLE, :2] == pytest.approx((500.0, 900.0))
    assert held[ANKLE, 2] >= 0.5
    assert feet.hold(t + 1, _person(ankle=(800.0, 600.0), conf=0.0))[ANKLE, :2] == pytest.approx((500.0, 900.0))


def test_an_ankle_seen_well_is_left_alone_and_the_input_is_not_changed():
    feet = PlantedFeet()
    t = _seen(feet)
    moved = _person(ankle=(560.0, 900.0), conf=0.7)
    np.testing.assert_array_equal(feet.hold(t, moved), moved)
    bad = _person(ankle=(800.0, 600.0), conf=0.2)
    before = bad.copy()
    feet.hold(t + 0.03, bad)
    np.testing.assert_array_equal(bad, before)


def test_nothing_is_held_without_a_sighting_too_long_after_it_or_once_the_lifter_walked_off():
    bad = _person(ankle=(800.0, 600.0), conf=0.2)
    np.testing.assert_array_equal(PlantedFeet().hold(0.0, bad), bad)
    feet = PlantedFeet()
    t = _seen(feet)
    np.testing.assert_array_equal(feet.hold(t + 11, bad), bad)
    feet = PlantedFeet()
    t = _seen(feet)
    gone = _person(ankle=(800.0, 600.0), conf=0.2, hip_x=700.0)  # a torso length (200 px) from the foot
    np.testing.assert_array_equal(feet.hold(t, gone), gone)


def test_nobody_and_reset():
    feet = PlantedFeet()
    t = _seen(feet)
    assert feet.hold(t, None) is None
    feet.reset()
    bad = _person(ankle=(800.0, 600.0), conf=0.2)
    np.testing.assert_array_equal(feet.hold(t, bad), bad)


def _dark_legs(frames, seed=0):
    """Ankles unseen while the knees are bent: low confidence, anywhere within a shank of the real place."""
    rng, out = np.random.default_rng(seed), []
    for p in frames:
        k = p.kps
        if k is not None:
            k = k.copy()
            for s in ("left", "right"):
                h, n, a = (k[KP[f"{s}_{j}"], :2] for j in ("hip", "knee", "ankle"))
                u, v = h - n, a - n
                cos = (u @ v) / max(np.linalg.norm(u) * np.linalg.norm(v), 1e-9)
                if p.camera == "front" or np.degrees(np.arccos(np.clip(cos, -1, 1))) < 140:
                    k[KP[f"{s}_ankle"], :2] += rng.uniform(-1, 1, 2) * np.linalg.norm(v)
                    k[KP[f"{s}_ankle"], 2] = 0.31
            p = dataclasses.replace(p, kps=k)
        out.append(p)
    return out


def _depths(exercise, frames):
    sink = ListSink()
    coord = Coordinator({"squat": exercise}, sink, cameras={"side": side_camera(), "front": front_camera()})
    coord.set_mode("active", "squat", now=frames[0].t)
    for p in frames:
        coord.handle(p, now=p.t_pose_done)
        coord.tick(now=p.t_pose_done)
    coord.tick(now=frames[-1].t_pose_done + 30)
    return [e["metrics"]["depth"] for e in sink.events if e["type"] == "rep"]


def test_the_squat_holds_its_feet_and_so_survives_dark_legs():
    assert SQUAT.planted_feet
    assert {slug for slug, e in EX.items() if e.planted_feet} == {"squat"}
    clean = simulated_pose_frames(reps=3)
    dark = _dark_legs(clean)
    expected = _depths(SQUAT, clean)
    assert len(expected) == 3
    assert _depths(SQUAT, dark) == pytest.approx(expected, abs=6)
    without = _depths(dataclasses.replace(SQUAT, planted_feet=False), dark)
    assert len(without) != 3 or max(abs(a - b) for a, b in zip(without, expected)) > 15  # the fault is reproduced


@pytest.mark.parametrize("bad", ["yes", 1])
def test_planted_feet_must_be_true_or_false(tmp_path, bad):
    text = resources.files("gymvision").joinpath("exercises.yaml").read_text()
    path = tmp_path / "exercises.yaml"
    path.write_text(text.replace("planted_feet: true", f"planted_feet: {bad!r}", 1))
    with pytest.raises(ValueError, match="planted_feet"):
        load_exercises(path)
