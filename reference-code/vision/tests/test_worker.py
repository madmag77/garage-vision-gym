import threading
import time

import cv2
import numpy as np
import pytest

from gymvision.keypoints import KP
from gymvision.live.frames import Frame, PoseFrame
from gymvision.live.preview import render_preview
from gymvision.live.worker import CameraConfig, CameraHealth, CameraLoop, PoseConfig, Preview, run_camera

IMAGE = np.zeros((1920, 1080, 3), np.uint8)


def _lifter():
    kps = np.zeros((26, 2))
    kps[:, 0] = 540 + np.linspace(-100, 100, 26)
    kps[:, 1] = np.linspace(500, 1340, 26)
    for name in ("left_ankle", "right_ankle", "left_heel", "right_heel"):
        kps[KP[name]] = (540, 1340)
    return kps, np.full(26, 0.9)


class FakeEstimator:
    def __init__(self):
        self.det_every, self.last_detected, self.calls, self.warmed = 5, False, 0, 0

    def warmup(self, image):
        self.warmed += 1

    def __call__(self, image):
        self.last_detected = self.calls % self.det_every == 0
        self.calls += 1
        kps, scores = _lifter()
        return kps[None], scores[None]


class FakeClock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


SIDE = CameraConfig("side", "test:", rotate=0, spot=(0.5, 0.7))


def _feed(loop, clock, n, age=0.03, fps=30.0):
    out = []
    for i in range(n):
        t = 100.0 + i / fps
        clock.t = t + age
        out += loop.process(Frame(t, IMAGE, i), 0)
    return out


def test_each_frame_gives_a_pose_frame_of_the_lifter():
    clock = FakeClock()
    est = FakeEstimator()
    out = _feed(CameraLoop(SIDE, PoseConfig(), est, clock), clock, 3)
    frames = [o for o in out if isinstance(o, PoseFrame)]
    assert len(frames) == 3 and est.warmed == 1
    f = frames[1]
    assert f.camera == "side" and f.kps.shape == (26, 3) and (f.width, f.height) == (1080, 1920)
    assert f.t_pose_done - f.t == pytest.approx(0.03) and f.det_every == 5


def test_previews_come_at_about_10_fps_as_small_jpegs():
    clock = FakeClock()
    out = _feed(CameraLoop(SIDE, PoseConfig(), FakeEstimator(), clock), clock, 30)
    previews = [o for o in out if isinstance(o, Preview)]
    assert 9 <= len(previews) <= 11
    image = cv2.imdecode(np.frombuffer(previews[0].jpeg, np.uint8), cv2.IMREAD_COLOR)
    assert image.shape == (640, 360, 3)


def test_late_frames_make_the_detector_run_less_often():
    clock = FakeClock()
    est = FakeEstimator()
    loop = CameraLoop(SIDE, PoseConfig(det_min=5, det_max=10), est, clock)
    _feed(loop, clock, 60, age=0.12)  # two late 30-frame windows in a row: sustained lateness
    assert est.det_every == 7
    health = loop.health()
    assert health.det_every == 7 and health.age_p95_ms == pytest.approx(120.0) and health.fps == pytest.approx(30.0)


def test_render_preview_draws_the_skeleton():
    kps, scores = _lifter()
    jpeg = render_preview(IMAGE, np.column_stack([kps, scores]), height=640)
    image = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
    assert image.max() > 100  # lines on a black frame


class ListSource:
    def __init__(self, frames):
        self.frames, self.closed = frames, False

    def __iter__(self):
        for f in self.frames:
            if self.closed:
                return
            time.sleep(1 / 120)
            yield f

    def close(self):
        self.closed = True


def test_run_camera_until_the_source_ends_and_record_it(tmp_path):
    frames = [Frame(time.time() + i / 30, IMAGE, i) for i in range(20)]
    out, stop = [], threading.Event()
    config = CameraConfig("side", "test:", rotate=0, record_dir=str(tmp_path))
    run_camera(
        config, PoseConfig(), out.append, stop, estimator=FakeEstimator(),
        source_factory=lambda spec, rotate, **kw: ListSource(frames), health_seconds=0.05,
    )  # fmt: skip
    poses = [o for o in out if isinstance(o, PoseFrame)]
    assert 5 <= len(poses) <= 20
    assert isinstance(out[-1], CameraHealth) and out[-1].status == "stopped"
    assert (tmp_path / "side.avi").exists() and (tmp_path / "side.meta.json").exists()


def test_a_camera_that_fails_before_its_replay_starts_does_not_leave_the_other_waiting():
    from types import SimpleNamespace

    from gymvision.live.worker import ReplayStart

    start = ReplayStart(threading.Barrier(2), SimpleNamespace(value=0.0), timeout_s=30.0)
    config = CameraConfig("front", "test:", rotate=0, replay_from=1000.0, replay_start=start)
    got = []
    waiter = threading.Thread(target=lambda: got.append(start.wait()))
    waiter.start()

    def broken_factory(spec, rotate, **kw):
        raise OSError("no such recording")

    with pytest.raises(OSError):
        run_camera(config, PoseConfig(), [].append, threading.Event(), estimator=FakeEstimator(),
                   source_factory=broken_factory)  # fmt: skip
    waiter.join(timeout=5.0)
    assert not waiter.is_alive() and got == [None]  # released at once, to start on its own


def test_run_camera_opens_its_source_at_the_configured_size():
    seen = []

    def factory(spec, rotate, **kw):
        seen.append(kw.get("size"))
        return ListSource([])

    for config in (CameraConfig("side", "test:", rotate=0), CameraConfig("side", "test:", rotate=0, size=(1280, 720))):
        run_camera(config, PoseConfig(), [].append, threading.Event(), estimator=FakeEstimator(),
                   source_factory=factory, health_seconds=0.05)  # fmt: skip
    assert seen == [(1920, 1080), (1280, 720)]
