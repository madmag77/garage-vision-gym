"""Pose estimation: a small interface, main-person selection, and the rtmlib implementation."""

from __future__ import annotations

import os
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Protocol

import numpy as np

from gymvision.keypoints import N_KEYPOINTS

TRACK_MIN_SCORE = 0.3  # keypoints below this don't shape a tracked box
TRACK_BOX_EXPANSION = 1.25  # rtmlib 0.0.16 pose_to_bbox's default
GPU_MEM_ENV = "GYM_VISION_GPU_MEM_GB"
GPU_MEM_GB_DEFAULT = 1.0  # per process (one per camera); the balanced models measured ~0.7 GB, CUDA context included


def gpu_mem_gb_setting() -> float:
    """GYM_VISION_GPU_MEM_GB: the VRAM cap of one process's ONNX Runtime sessions, in GB; 0 = no cap."""
    value = float(os.environ.get(GPU_MEM_ENV, GPU_MEM_GB_DEFAULT))
    if value < 0:
        raise ValueError(f"{GPU_MEM_ENV} must be >= 0, got {value}")
    return value


@contextmanager
def _cuda_provider_options(device: str, options: dict) -> Iterator[None]:
    """While rtmlib builds its sessions, give the CUDA provider `options` (e.g. gpu_mem_limit).

    rtmlib 0.0.16 has no provider options: BaseTool builds each session with
    providers=[RTMLIB_SETTINGS["onnxruntime"][device]], which may be a (name, options) tuple, as rtmlib's own
    "cuda:N" branch uses (for a device that is not a key there). So `device` gets that tuple as its entry for the
    duration, and the entry is put back as it was."""
    from rtmlib.tools import base  # installed in the GPU image only

    settings = base.RTMLIB_SETTINGS["onnxruntime"]
    had, old = device in settings, settings.get(device)
    options = dict(options)
    if device.startswith("cuda:"):
        options["device_id"] = int(device.split(":")[-1])
    settings[device] = ("CUDAExecutionProvider", options)
    try:
        yield
    finally:
        if had:
            settings[device] = old
        else:
            del settings[device]


class PoseEstimator(Protocol):
    def __call__(self, frame_bgr: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """Return (keypoints (N, 26, 2) in pixels, scores (N, 26)) for N detected people."""
        ...


def select_main_person(keypoints, scores, min_conf: float = 0.3) -> np.ndarray | None:
    """The person with the largest bounding box of confident keypoints, as (26, 3) [x, y, conf]."""
    kps = np.asarray(keypoints, dtype=float)
    sc = np.asarray(scores, dtype=float)
    if kps.ndim != 3 or kps.shape[0] == 0:
        return None
    best, best_area = None, -1.0  # a zero-area person (all confident points in one spot) still counts
    for i in range(kps.shape[0]):
        good = sc[i] >= min_conf
        if good.sum() < 3:
            continue
        pts = kps[i][good]
        area = float(np.ptp(pts[:, 0]) * np.ptp(pts[:, 1]))
        if area > best_area:
            best, best_area = i, area
    if best is None:
        return None
    return np.concatenate([kps[best], sc[best][:, None]], axis=1)


def bbox_from_keypoints(
    keypoints,
    scores,
    width: int,
    height: int,
    min_score: float = TRACK_MIN_SCORE,
    expansion: float = TRACK_BOX_EXPANSION,
) -> np.ndarray | None:
    """One person's (26, 2) keypoints -> the box to run pose on next frame, [x0, y0, x1, y1], or None.

    rtmlib 0.0.16 `pose_to_bbox`: the min/max box of the keypoints, grown about its centre by `expansion`. Unlike
    rtmlib, only finite keypoints scoring >= `min_score` count, so one wild low-confidence point can't blow the box
    up. The box is clipped to the frame. None for fewer than 2 such keypoints or an empty (clipped) box.
    """
    kps = np.asarray(keypoints, dtype=float)
    sc = np.asarray(scores, dtype=float)
    good = (sc >= min_score) & np.isfinite(kps).all(axis=1)
    if good.sum() < 2:
        return None
    pts = kps[good]
    lo, hi = pts.min(axis=0), pts.max(axis=0)
    center = (lo + hi) / 2
    lo, hi = center - (center - lo) * expansion, center + (hi - center) * expansion
    box = np.clip(np.concatenate([lo, hi]), 0.0, [width, height, width, height])
    if box[2] <= box[0] or box[3] <= box[1]:
        return None
    return box


class RtmlibEstimator:
    """RTMDet + RTMPose (Halpe-26, body with feet) through rtmlib / ONNX Runtime.

    Models download on first use into $XDG_CACHE_HOME/rtmlib (default ~/.cache/rtmlib). On the box
    XDG_CACHE_HOME points at /data/gym-app/cache, a plain directory on the HDD (see vision/README.md).

    `providers` holds the ONNX Runtime execution providers each session really got. rtmlib asks
    for CUDA but never checks, and ORT silently falls back to the CPU when the CUDA libraries
    don't match; with a "cuda" device that is an error here instead of a 10x slowdown.
    `model` injects a ready BodyWithFeet-like object (tests); by default rtmlib builds one.

    `det_every` > 1 runs the person detector only every that many frames, like rtmlib's `PoseTracker`
    `det_frequency`. On the frames in between, each person the pose model returned last frame gets a box from their
    keypoints (`bbox_from_keypoints`). When a tracked frame leaves no usable box (the person was lost), the detector
    runs again on the next frame. When the detector itself finds nobody, or nobody with a usable box, the frames up
    to the next scheduled detection return nobody without running either model, so an empty scene costs one
    detection per `det_every` frames and a person entering it is picked up within `det_every - 1` frames. The
    estimator is then stateful: feed it one stream's frames in order. `det_every=1` detects on every frame.
    `det_every` may be changed between calls (the live adaptive controller does).

    On CUDA the two sessions share a VRAM cap of `gpu_mem_gb` (default: GYM_VISION_GPU_MEM_GB, else 1 GB; 0 = none),
    half each as ONNX Runtime's gpu_mem_limit: the GPU is shared with training. It bounds ORT's memory arena, not
    the CUDA context or cuDNN's workspace.
    """

    def __init__(
        self,
        mode: str = "balanced",
        device: str = "cuda",
        model=None,
        det_every: int = 1,
        gpu_mem_gb: float | None = None,
    ) -> None:
        if det_every < 1:
            raise ValueError(f"det_every must be >= 1, got {det_every}")
        self.det_every = det_every
        self._tracked: np.ndarray | None = None  # (k, 4) boxes from the last output; None: nobody to track
        self._redetect = True  # run the detector on the next frame whatever the cadence (fresh, or a person lost)
        self._since_det = 0  # frames processed since the detector last ran
        self.last_detected = False  # whether the last call ran the detector (stats)
        if model is None:
            from rtmlib import BodyWithFeet  # installed in the GPU image only

            cap_gb = gpu_mem_gb_setting() if gpu_mem_gb is None else gpu_mem_gb
            if device.startswith("cuda") and cap_gb > 0:
                with _cuda_provider_options(device, {"gpu_mem_limit": int(cap_gb * (1 << 30)) // 2}):
                    model = BodyWithFeet(mode=mode, backend="onnxruntime", device=device)
            else:
                model = BodyWithFeet(mode=mode, backend="onnxruntime", device=device)
        self._model = model
        self.providers: dict[str, list[str]] = {
            "det": list(model.det_model.session.get_providers()),
            "pose": list(model.pose_model.session.get_providers()),
        }
        if device.startswith("cuda"):
            for name, active in self.providers.items():
                if not active or active[0] != "CUDAExecutionProvider":
                    raise RuntimeError(
                        f"{name} model is not running on CUDA (active providers: {active}); "
                        "ONNX Runtime fell back, check the CUDA/cuDNN libraries in the image"
                    )

    def __call__(self, frame_bgr: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        # Detector and pose model separately: given no boxes, rtmlib's RTMPose runs on the whole frame and
        # always "finds" someone.
        detected = self._redetect or self._since_det >= self.det_every
        self.last_detected = detected
        if detected:
            bboxes = self._model.det_model(frame_bgr)
            self._since_det = 0
        else:
            bboxes = self._tracked if self._tracked is not None else ()
        self._since_det += 1
        self._tracked = None
        self._redetect = False
        if len(bboxes) == 0:
            return np.zeros((0, N_KEYPOINTS, 2)), np.zeros((0, N_KEYPOINTS))
        keypoints, scores = self._model.pose_model(frame_bgr, bboxes=bboxes)
        keypoints, scores = np.asarray(keypoints, dtype=float), np.asarray(scores, dtype=float)
        if self.det_every > 1:
            height, width = frame_bgr.shape[:2]
            boxes = [bbox_from_keypoints(k, s, width, height) for k, s in zip(keypoints, scores, strict=True)]
            boxes = [b for b in boxes if b is not None]
            self._tracked = np.stack(boxes) if boxes else None
            # a tracked person lost: look again next frame. The detector's own empty result waits for the cadence.
            self._redetect = self._tracked is None and not detected
        return keypoints, scores

    def warmup(self, frame_bgr: np.ndarray) -> None:
        """Run the detector once and the pose model once on the whole frame, so both ONNX Runtime sessions do their
        first-call setup (about 250 ms on CUDA) now rather than on the first frame with a person in it. Whatever the
        detector finds is ignored, and the tracking state is left as it was."""
        self._model.det_model(frame_bgr)
        height, width = frame_bgr.shape[:2]
        self._model.pose_model(frame_bgr, bboxes=np.array([[0.0, 0.0, width, height]]))
