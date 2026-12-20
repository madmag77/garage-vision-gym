import numpy as np

from gymvision.keypoints import KP
from gymvision.live.tracking import FOOT_JOINTS, MainPersonTracker

W, H = 1080, 1920


def _person(cx, feet_y, height, conf=0.9):
    """A standing person: keypoints spread over a box `height` tall centred on cx, feet on feet_y."""
    kps = np.zeros((26, 2))
    kps[:, 0] = cx + np.linspace(-0.15, 0.15, 26) * height
    kps[:, 1] = np.linspace(feet_y - height, feet_y, 26)
    for name in FOOT_JOINTS:
        kps[KP[name]] = (cx, feet_y)
    return kps, np.full(26, conf)


LIFTER = _person(540, 0.7 * H, 900)  # feet on the spot (0.5, 0.7)


def _frame(*people):
    return np.stack([p[0] for p in people]), np.stack([p[1] for p in people])


def _is(selected, person):
    return selected is not None and np.allclose(selected[:, :2], person[0])


def test_first_frame_takes_the_person_on_the_spot_not_the_biggest():
    passer_by = _person(300, 1900, 1500)  # between the camera and the spot: bigger, feet lower in the image
    tracker = MainPersonTracker(spot=(0.5, 0.7))
    selected = tracker.select(0.0, *_frame(passer_by, LIFTER), W, H)
    assert _is(selected, LIFTER)
    assert selected.shape == (26, 3) and np.allclose(selected[:, 2], 0.9)


def test_a_passer_by_crossing_the_frame_never_takes_over():
    tracker = MainPersonTracker(spot=(0.5, 0.7))
    for i, cx in enumerate(np.linspace(-200, 1300, 45)):
        selected = tracker.select(i / 30, *_frame(_person(cx, 1900, 1500), LIFTER), W, H)
        assert _is(selected, LIFTER)


def test_while_the_lifter_is_missing_nobody_else_is_taken():
    tracker = MainPersonTracker(spot=(0.5, 0.7))
    near = _person(700, 1900, 1500)
    assert _is(tracker.select(0.0, *_frame(LIFTER), W, H), LIFTER)
    for i in range(1, 6):
        assert tracker.select(i / 30, *_frame(near), W, H) is None
    assert _is(tracker.select(6 / 30, *_frame(near, LIFTER), W, H), LIFTER)


def test_after_losing_the_lifter_for_a_while_the_person_on_the_spot_is_taken():
    tracker = MainPersonTracker(spot=(0.5, 0.7), lost_seconds=1.0)
    assert _is(tracker.select(0.0, *_frame(LIFTER), W, H), LIFTER)
    other = _person(560, 0.7 * H, 950)
    assert _is(tracker.select(2.0, *_frame(other), W, H), other)


def test_nobody_or_only_unsure_people_give_none():
    tracker = MainPersonTracker()
    assert tracker.select(0.0, np.zeros((0, 26, 2)), np.zeros((0, 26)), W, H) is None
    faint = _person(540, 0.7 * H, 900, conf=0.1)
    assert tracker.select(0.1, *_frame(faint), W, H) is None


def test_a_passer_by_hiding_the_lifter_does_not_take_over():
    # someone walks past slightly in front of the lifter; while they overlap, pose sees only them. Their centre comes
    # within reach of the lifter's, but their feet are well in front of the lifter's and they look bigger.
    for feet, height in [(1900, 1500), (1800, 1300), (1700, 1200), (1650, 1100)]:
        tracker = MainPersonTracker(spot=(0.5, 0.7))
        assert _is(tracker.select(0.0, *_frame(LIFTER), W, H), LIFTER)
        for i, cx in enumerate(np.linspace(-200, 1300, 45)):
            passer = _person(cx, feet, height)
            hidden = abs(cx - 540) < 200
            selected = tracker.select((i + 1) / 30, *(_frame(passer) if hidden else _frame(passer, LIFTER)), W, H)
            assert selected is None if hidden else _is(selected, LIFTER), (feet, height, i)


def test_the_lifter_is_followed_through_a_squat():
    tracker = MainPersonTracker(spot=(0.5, 0.7))
    for i, height in enumerate([*np.linspace(900, 560, 25), *np.linspace(560, 900, 25)]):  # down and up in ~1.7 s
        lifter = _person(540 + 40 * np.sin(i / 8), 0.7 * H, height)
        assert _is(tracker.select(i / 30, *_frame(lifter), W, H), lifter), i


def test_the_lifter_is_kept_while_plates_hide_their_feet():
    # recorded deadlifts: at the floor the plates hide the feet, the guessed ones jump by up to half the body's size
    # from frame to frame, and the lifter was dropped for up to 1 s at a time, which can lose a rep
    tracker = MainPersonTracker(spot=(0.5, 0.7))
    for i in range(60):
        kps, scores = _person(540, 0.7 * H, 900)
        if i % 4 == 1:  # guessed well off to the side and higher up
            for name in FOOT_JOINTS:
                kps[KP[name]] = (540 + 250, 0.7 * H - 300)
        if i % 4 == 3:  # not guessed at all
            scores[[KP[name] for name in FOOT_JOINTS]] = 0.1
        assert _is(tracker.select(i / 30, *_frame((kps, scores)), W, H), (kps, scores)), i


def test_the_same_torso_is_needed_when_the_feet_jump():
    # feet that jump with the torso somewhere else (someone in front of the lifter, as big as them): not the lifter
    for dx, dy in [(0.0, 260.0), (200.0, 200.0)]:  # past max_jump (0.25 of 950 px)
        tracker = MainPersonTracker(spot=(0.5, 0.7))
        assert _is(tracker.select(0.0, *_frame(LIFTER), W, H), LIFTER)
        other = _person(540 + dx, 0.7 * H + dy, 900)
        assert tracker.select(1 / 30, *_frame(other), W, H) is None, (dx, dy)
