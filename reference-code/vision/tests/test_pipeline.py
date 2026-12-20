import numpy as np
import pytest

from gymvision.exercises import load_exercises
from gymvision.keypoints import KP
from gymvision.live.counter import RepCounted, count_live
from gymvision.pipeline import count_reps

from synthetic import fast_rep_seconds, lay_down, rep_profile, sequence_for_signal

EXERCISES = load_exercises()


def _rest_and_far(ex):
    """Signal values comfortably past the rest threshold and past full range of motion."""
    c = ex.counter
    gap = abs(c.rest_threshold - c.far_threshold)
    sign = 1.0 if c.rest_side == "high" else -1.0
    rest = c.rest_threshold + sign * 0.5 * gap
    far = c.full_rom_threshold - sign * 0.5 * gap
    if ex.signal.endswith("_angle"):
        rest, far = (float(np.clip(x, 5.0, 178.0)) for x in (rest, far))
    return rest, far


@pytest.mark.parametrize("rep_seconds", [2.0, 1.2])
@pytest.mark.parametrize("slug", sorted(EXERCISES))
def test_counts_five_clean_reps(slug, rep_seconds):
    ex = EXERCISES[slug]
    rest, far = _rest_and_far(ex)
    t, v = rep_profile(5, rest=rest, far=far, rep_seconds=fast_rep_seconds(slug, rep_seconds))
    seq = sequence_for_signal(ex.signal, t, v, noise_px=3.0)
    if ex.min_torso_tilt is not None and ex.signal == "wrist_height":
        seq = lay_down(seq, ("left",))  # the bench is pressed lying down
    result = count_reps(seq, ex)
    assert result.exercise == slug
    assert result.count == 5
    assert result.partial_count == 0


def test_squat_above_parallel_is_partial_and_not_counted():
    t, v = rep_profile(3, rest=175, far=108)
    result = count_reps(sequence_for_signal("knee_angle", t, v, noise_px=1.0), EXERCISES["squat"])
    assert (result.count, result.partial_count, len(result.reps)) == (0, 3, 3)


# Each exercise's bar: squat on the shoulders, deadlift in the hands. Torso = 200 px in both.
BAR_JOINT = {"squat": "shoulder", "deadlift": "wrist"}
BAR_SETS = ["squat", "deadlift"]


def _set_with_bar(slug: str, drift_px_on_rep2: float = 0.0):
    """5 reps (30 fps, 2 s reps, 1 s holds) with a visible shoulder, hip and wrist on the left side;
    the joint carrying the bar slides sideways during rep 2."""
    if slug == "squat":
        t, v = rep_profile(5, rest=175, far=80)
        seq = sequence_for_signal("knee_angle", t, v, noise_px=1.0)  # hip at (500, 600)
        seq.kps[:, KP["left_shoulder"]] = (500.0, 400.0, 0.9)
        seq.kps[:, KP["left_wrist"]] = (520.0, 420.0, 0.9)  # hands on the bar behind the neck
    else:
        t, v = rep_profile(5, rest=90, far=178)
        seq = sequence_for_signal("hip_angle", t, v, noise_px=1.0)  # shoulder (500, 600), hip (500, 800)
        seq.kps[:, KP["left_wrist"]] = (520.0, 700.0, 0.9)  # hands hanging, holding the bar
    n_rep, n_hold = 60, 30
    start = n_hold + n_rep + n_hold
    seq.kps[start : start + n_rep, KP[f"left_{BAR_JOINT[slug]}"], 0] += np.linspace(0.0, drift_px_on_rep2, n_rep)
    return seq


@pytest.mark.parametrize("slug", BAR_SETS)
def test_movement_with_a_drifting_bar_is_rejected(slug):
    result = count_reps(_set_with_bar(slug, 150.0), EXERCISES[slug])
    assert result.count == 4
    assert [r.index for r in result.reps] == [1, 2, 3, 4]
    (rejected,) = result.rejected
    assert "drifted" in rejected.reason


@pytest.mark.parametrize("slug", BAR_SETS)
def test_a_steady_bar_is_kept(slug):
    assert count_reps(_set_with_bar(slug, 20.0), EXERCISES[slug]).count == 5


def test_squat_drift_follows_the_shoulders_not_the_hands():
    # Real failure (golden squat-02): in a back squat the hands sit behind the head on the bar. The
    # wrist is barely confident (0.3-0.5) and its x jitters by up to 0.57 torso lengths per rep,
    # while the shoulders, which carry the bar, move 0.17-0.28.
    seq = _set_with_bar("squat")
    rng = np.random.default_rng(3)
    seq.kps[:, KP["left_wrist"], 2] = 0.4
    seq.kps[:, KP["left_wrist"], 0] += rng.uniform(-60.0, 60.0, len(seq))  # p95-p5 ~ 0.54 torso lengths
    result = count_reps(seq, EXERCISES["squat"])
    assert result.count == 5, result.rejected


def test_deadlift_ignores_standing_up_after_the_set():
    t, v = rep_profile(5, rest=90, far=178)
    v = np.concatenate([v, np.linspace(90, 178, 30), np.full(60, 178.0)])
    t = np.arange(len(v)) / 30.0
    result = count_reps(sequence_for_signal("hip_angle", t, v, noise_px=3.0), EXERCISES["deadlift"])
    assert result.count == 5


def test_overhead_press_from_the_rack_ignores_lowering_the_arms():
    # rack -> press (rep 1) -> 4 more cycles -> lower to rack -> arms down by the sides
    t, v = rep_profile(4, rest=1.2, far=0.05, start_at_far=True)
    v = np.concatenate([v, np.linspace(1.2, -1.0, 45), np.full(60, -1.0)])
    t = np.arange(len(v)) / 30.0
    result = count_reps(sequence_for_signal("wrist_height", t, v, noise_px=3.0), EXERCISES["overhead_press"])
    assert result.count == 5


def test_romanian_deadlift_ignores_the_initial_pull_from_the_floor():
    t, v = rep_profile(5, rest=175, far=100, start_at_far=True)
    result = count_reps(sequence_for_signal("hip_angle", t, v, noise_px=3.0), EXERCISES["romanian_deadlift"])
    assert result.count == 5


def test_no_person_counts_nothing():
    t, v = rep_profile(3, rest=175, far=80)
    seq = sequence_for_signal("knee_angle", t, v)
    seq.kps[:] = np.nan
    assert count_reps(seq, EXERCISES["squat"]).count == 0


def test_squat_with_an_undetected_descent_still_counts():
    t, v = rep_profile(3, rest=175, far=80)
    seq = sequence_for_signal("knee_angle", t, v, noise_px=1.0)
    seq.kps[122:148] = np.nan  # nobody detected during rep 2's descent
    result = count_reps(seq, EXERCISES["squat"])
    assert result.count == 3, result.rejected


@pytest.mark.parametrize("slug", BAR_SETS)
def test_bar_drift_uses_the_more_confident_side(slug):
    # both sides visible everywhere; the left bar joint is barely confident and jitters, the right is clean
    seq = _set_with_bar(slug)
    for part in ("shoulder", "hip", "wrist"):
        seq.kps[:, KP[f"right_{part}"]] = seq.kps[:, KP[f"left_{part}"]]
        seq.kps[:, KP[f"right_{part}"], 2] = 0.9
    joint = KP[f"left_{BAR_JOINT[slug]}"]
    rng = np.random.default_rng(1)
    seq.kps[:, joint, 2] = 0.35
    seq.kps[:, joint, 0] += rng.uniform(-40.0, 40.0, len(seq))
    result = count_reps(seq, EXERCISES[slug])
    assert result.count == 5, result.rejected


@pytest.mark.parametrize("slug", BAR_SETS)
def test_one_outlier_bar_frame_does_not_reject_a_rep(slug):
    seq = _set_with_bar(slug)
    seq.kps[150, KP[f"left_{BAR_JOINT[slug]}"], 0] += 80.0  # mid rep 2; max_bar_drift is 0.35 * 200 px = 70 px
    result = count_reps(seq, EXERCISES[slug])
    assert result.count == 5, result.rejected


@pytest.mark.parametrize("seed", [0, 1, 2, 3])
@pytest.mark.parametrize("noise_px", [3.0, 6.0])
@pytest.mark.parametrize("concentric_seconds", [0.5, 0.6])
def test_brisk_first_press_from_the_rack_is_counted(concentric_seconds, noise_px, seed):
    # 5 presses, the first from the rack: its rise to lockout is a half cycle, checked against half
    # of min_rep_seconds (a full cycle at the same pace would take 2 * concentric_seconds)
    t, v = rep_profile(4, rest=1.2, far=0.05, rep_seconds=2 * concentric_seconds, start_at_far=True)
    seq = sequence_for_signal("wrist_height", t, v, noise_px=noise_px, seed=seed)
    result = count_reps(seq, EXERCISES["overhead_press"])
    assert result.count == 5, result.rejected


@pytest.mark.parametrize("gap_seconds", [3.0, 11.4])
def test_squat_after_a_long_undetected_wait_still_counts(gap_seconds):
    # 3 squats; before rep 2 the lifter stands undetected, then is seen again partway down
    t, v = rep_profile(3, rest=175, far=80)
    gap = int(round(gap_seconds * 30))
    v = np.concatenate([v[:120], np.full(gap, 175.0), v[120:]])
    t = np.arange(len(v)) / 30.0
    seq = sequence_for_signal("knee_angle", t, v, noise_px=1.0)
    seq.kps[120 : 120 + gap + 12] = np.nan
    result = count_reps(seq, EXERCISES["squat"])
    assert result.count == 3, result.rejected


@pytest.mark.parametrize("seed", range(6))
@pytest.mark.parametrize(
    "concentric_seconds, noise_px", [(0.5, 3.0), (0.5, 6.0), (1.0, 6.0), (1.0, 10.0), (2.0, 6.0), (2.0, 10.0)]
)
def test_first_press_from_the_rack_reports_the_rack_as_its_extreme(concentric_seconds, noise_px, seed):
    # arms down, bring the bar to the rack, then 5 presses (the first from the rack). Noise dips during
    # a slow first rise must not move its start (and extreme) up past full_rom_threshold; 10 px is
    # where that flagged up to a quarter of slow first presses partial.
    _, presses = rep_profile(4, rest=1.2, far=0.05, rep_seconds=2 * concentric_seconds, start_at_far=True)
    v = np.concatenate([np.full(90, -1.0), np.linspace(-1.0, 0.05, 30), presses])
    t = np.arange(len(v)) / 30.0
    seq = sequence_for_signal("wrist_height", t, v, noise_px=noise_px, seed=seed)
    ex = EXERCISES["overhead_press"]
    result = count_reps(seq, ex)
    assert result.count == 5, (result.reps, result.rejected)
    first = result.reps[0]
    assert first.t_start <= first.t_far < first.t_end
    assert -0.2 < first.extreme <= ex.counter.full_rom_threshold


@pytest.mark.parametrize("seed", range(4))
@pytest.mark.parametrize("live", [False, True])
@pytest.mark.parametrize("bottom", [0.20, 0.28])
def test_overhead_press_counts_the_lifters_real_range_as_full_reps(live, seed, bottom):
    # The recorded workout (side camera, 2D): lockouts peaked at 0.94-1.02 torso lengths above the shoulder and the
    # bar came down to 0.02-0.20; tired, to 0.28 (called partial then, at 0.25). Five presses
    # from the rack at the edges of that range: all counted, none partial.
    t, v = rep_profile(4, rest=0.94, far=bottom, rep_seconds=2.4, hold_seconds=0.5, start_at_far=True)
    seq = sequence_for_signal("wrist_height", t, v, noise_px=3.0, seed=seed)
    ex = EXERCISES["overhead_press"]
    if live:
        reps = [e for e in count_live(seq, ex) if isinstance(e, RepCounted)]
        assert [e.rep.partial for e in reps] == [False] * 5
    else:
        result = count_reps(seq, ex)
        assert result.count == 5 and result.partial_count == 0, (result.reps, result.rejected)
