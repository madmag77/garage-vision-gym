"""Triangulating keypoints from two or more calibrated views."""

from __future__ import annotations

from collections.abc import Sequence

import numpy as np

from gymvision.fusion.camera import CameraModel
from gymvision.keypoints import KP, N_KEYPOINTS

PAIRS = [(KP[name], KP["right_" + name[len("left_") :]]) for name in KP if name.startswith("left_")]
SWAP = np.arange(N_KEYPOINTS)  # index permutation that swaps every left/right pair
for _l, _r in PAIRS:
    SWAP[_l], SWAP[_r] = _r, _l


def triangulate(
    cameras: Sequence[CameraModel],
    keypoints: Sequence[np.ndarray],
    min_conf: float = 0.3,
    max_reproj_px: float = 20.0,
    swap_margin_px: float = 8.0,
    assist_conf: float | None = None,
) -> np.ndarray:
    """(N, 4) [x, y, z, conf] in the cameras' world frame from one frame of (N, 3) [u, v, conf] keypoints per camera.

    Each view where a joint has confidence >= min_conf adds the two DLT rows of its undistorted, normalised point,
    scaled by that confidence, so a doubtful view pulls less. A joint seen in fewer than two views, behind a camera,
    or reprojecting more than max_reproj_px from any view that saw it is NaN. conf is the lowest confidence among the
    views used.

    assist_conf (off by default): a joint seen confidently (>= min_conf) in one view may also use a view that saw it
    only weakly (assist_conf <= conf < min_conf), e.g. the far arm hidden behind the body from the side camera, which
    pose still places roughly. The weak view, weighted by its low confidence, supplies the depth along the confident
    view's ray and must pass the same reprojection gate; the joint's conf is that of its confident views. A weak view
    that puts the joint somewhere else (a far arm drawn over the near one) fails the gate and the joint stays NaN.

    Left/right swaps: pose models swap a person's left and right in a view, the whole body (the front camera faces
    the lifter) or one pair (crossing knees). With the cameras about 90 degrees apart a swapped joint moves along the
    side camera's line of sight, so it can still pass the reprojection gate (a swapped knee: 10-16 px). So every view
    after the first is also triangulated with all Halpe-26 left/right pairs swapped, and with a pair's cost being the
    reprojection error of its two joints (a joint that does not triangulate costs max_reproj_px):
    1. the whole view is taken as swapped when that lowers the total cost over all pairs by more than swap_margin_px;
    2. then each pair takes the other assignment when that lowers its own cost by more than swap_margin_px, but only
       when the current labels fit it clearly badly (a joint reprojecting more than max_reproj_px / 2) and both
       joints triangulate under both labellings. With the views about 90 degrees apart both labellings of a pair
       often cost about the same, so without those guards the margin flips on pixel noise; worst when the far joint
       is NaN (far side hidden from the side camera), where the near joint would pair with the front's far joint.
    The output uses the first view's (the side camera's) labels. A pair that lies along the side camera's line of
    sight (hips, shoulders) costs the same either way, so it follows the whole-view decision.
    """
    cams = list(cameras)
    views = [np.asarray(k, dtype=float) for k in keypoints]
    if len(cams) != len(views) or len(cams) < 2:
        raise ValueError(f"need one keypoint array per camera and at least two cameras, got {len(cams)}/{len(views)}")
    out, err = _solve(cams, views, min_conf, max_reproj_px, assist_conf)
    if views[0].shape[0] != N_KEYPOINTS:
        return out
    paired = [j for pair in PAIRS for j in pair]
    for i in range(1, len(views)):
        swapped = [*views[:i], views[i][SWAP], *views[i + 1 :]]
        alt_out, alt_err = _solve(cams, swapped, min_conf, max_reproj_px, assist_conf)
        cost, alt_cost = np.minimum(err, max_reproj_px), np.minimum(alt_err, max_reproj_px)
        if alt_cost[paired].sum() < cost[paired].sum() - swap_margin_px:  # the view sees the lifter the wrong way round
            (out, err, cost), (alt_out, alt_err, alt_cost) = (alt_out, alt_err, alt_cost), (out, err, cost)
        for left, right in PAIRS:
            pair = [left, right]
            if (
                err[pair].max() > max_reproj_px / 2  # the current labels fit this pair clearly badly
                and np.isfinite(err[pair]).all()
                and np.isfinite(alt_err[pair]).all()
                and alt_cost[pair].sum() < cost[pair].sum() - swap_margin_px
            ):
                out[pair], err[pair] = alt_out[pair], alt_err[pair]
    return out


def _solve(
    cams: list[CameraModel], views: list[np.ndarray], min_conf: float, max_reproj_px: float, assist_conf: float | None
):
    """(out (N, 4), err (N,)): the joints as triangulate() gives them, and each one's worst reprojection error in
    pixels over the views used (inf where the joint is NaN)."""
    n = views[0].shape[0]
    # (V, N); a joint without a pixel position in a view (NaN) is not seen there, whatever its confidence
    conf = np.stack(
        [np.where(np.isfinite(v[:, :2]).all(axis=1), np.nan_to_num(v[:, 2], nan=-1.0), -1.0) for v in views]
    )
    strong = conf >= min_conf
    valid = strong.copy()  # the views each joint is triangulated from
    if assist_conf is not None:
        valid |= (conf >= assist_conf) & strong.any(axis=0)
    A = np.zeros((n, 2 * len(cams), 4))
    for i, (cam, v) in enumerate(zip(cams, views)):
        xy = cam.normalize(np.nan_to_num(v[:, :2]))
        w = np.where(valid[i], conf[i], 0.0)[:, None]
        P = cam.P
        A[:, 2 * i] = w * (xy[:, :1] * P[2] - P[0])
        A[:, 2 * i + 1] = w * (xy[:, 1:2] * P[2] - P[1])
    _, _, vt = np.linalg.svd(A)
    Xh = vt[:, -1, :]
    with np.errstate(invalid="ignore", divide="ignore"):
        X = Xh[:, :3] / Xh[:, 3:4]
    ok = (valid.sum(axis=0) >= 2) & strong.any(axis=0) & np.isfinite(X).all(axis=1)
    Xs = np.where(ok[:, None], X, 0.0)  # not-ok rows (NaN, or inf for w = 0) are output as NaN; keep them finite here
    worst = np.zeros(n)
    for i, (cam, v) in enumerate(zip(cams, views)):
        in_front = cam.to_camera(Xs)[:, 2] > 0
        with np.errstate(invalid="ignore"):
            dist = np.linalg.norm(cam.project(Xs) - v[:, :2], axis=1)
            close = dist <= max_reproj_px
        ok &= ~valid[i] | (in_front & close)
        worst = np.where(valid[i], np.fmax(worst, dist), worst)
    out = np.full((n, 4), np.nan)
    out[ok, :3] = X[ok]
    out[ok, 3] = np.where(strong, conf, np.inf).min(axis=0)[ok]
    return out, np.where(ok, worst, np.inf)
