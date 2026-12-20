"""A rep done with the torso at the left or right edge of the side camera's image is rejected as "frame_edge": the
lifter works in the middle of the frame, and someone at its edge (walking past, loading plates, racking a bar) is not
lifting. On the recorded workout every real rep had its torso at 47-63% of the image width, every phantom at 1-6%
or 98-100%."""

import pytest

from gymvision.counter import REJECT_CODES
from gymvision.exercises import load_exercises
from gymvision.keypoints import KP
from gymvision.live.counter import LiveConfig, LiveCounter, RepCounted, RepRejected
from gymvision.signals import side_values

from synthetic import rep_profile, sequence_for_signal

EX = load_exercises()
TORSO = [KP[f"{s}_{j}"] for s in ("left", "right") for j in ("shoulder", "hip")]


def _press(torso_x_fraction=None, torso_conf=0.9):
    """Two overhead presses; the torso (shoulder and hip of the working side) moved to torso_x_fraction of the width,
    the wrist kept beside the shoulder so the signal is unchanged."""
    ex = EX["overhead_press"]
    c = ex.counter
    t, v = rep_profile(2, rest=c.rest_threshold + 0.2, far=c.full_rom_threshold - 0.1)
    seq = sequence_for_signal("wrist_height", t, v, side="right", noise_px=1.0)
    if torso_x_fraction is not None:
        dx = torso_x_fraction * seq.width - seq.kps[0, KP["right_shoulder"], 0]
        for j in ("shoulder", "hip", "wrist"):
            seq.kps[:, KP[f"right_{j}"], 0] += dx
        seq.kps[:, [KP["right_shoulder"], KP["right_hip"]], 2] = torso_conf
    return ex, seq


def _run(ex, seq, config=LiveConfig()):
    counter = LiveCounter(ex, config, (seq.width, seq.height))
    events = []
    for ti, kps in zip(seq.t, seq.kps):
        events += counter.update(float(ti), side_values(kps, ex.signal), kps)
    return events


def _counted(events):
    return [e for e in events if isinstance(e, RepCounted)]


def _edge(events):
    return [e for e in events if isinstance(e, RepRejected) and e.code == "frame_edge"]


def test_frame_edge_is_a_stable_reject_code():
    assert "frame_edge" in REJECT_CODES


@pytest.mark.parametrize("x", [0.03, 0.97])
def test_a_rep_with_the_torso_at_the_image_edge_is_rejected(x):
    events = _run(*_press(x))
    assert _counted(events) == []
    rejected = _edge(events)
    assert len(rejected) == 2 and rejected[0].side == "right"
    assert "edge of the side camera's image" in rejected[0].reason


@pytest.mark.parametrize("x", [0.2, 0.5, 0.8])
def test_reps_away_from_the_edges_count(x):
    events = _run(*_press(x))
    assert len(_counted(events)) == 2 and _edge(events) == []


def test_the_margin_is_configurable():
    ex, seq = _press(0.2)
    assert len(_edge(_run(ex, seq, LiveConfig(frame_edge_margin=0.25)))) == 2


def test_a_rep_with_no_confident_torso_is_kept():
    """A 3D rep (values from the fusion) whose side-camera torso was not confident: its position is unknown."""
    ex, seq = _press(0.5)
    _, edge = _press(0.03, torso_conf=0.1)
    counter = LiveCounter(ex, LiveConfig(), (seq.width, seq.height))
    events = []
    for ti, kps, kps2d in zip(seq.t, seq.kps, edge.kps):
        events += counter.update(float(ti), side_values(kps, ex.signal), kps2d, {"left": "3d", "right": "3d"})
    assert len(_counted(events)) == 2 and _edge(events) == []


def test_without_the_frame_size_the_edge_is_not_checked():
    ex, seq = _press(0.03)
    counter = LiveCounter(ex)
    events = []
    for ti, kps in zip(seq.t, seq.kps):
        events += counter.update(float(ti), side_values(kps, ex.signal), kps)
    assert len(_counted(events)) == 2


def test_the_torso_position_is_the_median_over_the_rep():
    """A few frames of the torso guessed at the edge (a pose glitch) do not reject a rep done in the middle."""
    ex, seq = _press(0.5)
    seq.kps[50:56, TORSO, 0] = 10.0
    assert _edge(_run(ex, seq)) == []
