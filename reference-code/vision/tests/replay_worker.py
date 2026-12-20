"""A camera-process target for spawned workers in tests: run_camera with a fake pose estimator, after a delay that
stands in for loading the pose models (CameraConfig.name -> seconds in SLOW_START). Every target takes the optional
fifth argument M3 adds (a queue of clip commands per camera process) and ignores it."""

from __future__ import annotations

import time

import numpy as np

SLOW_START = {"side": 0.1, "front": 2.0}


class _Estimator:
    det_every, last_detected = 5, False

    def warmup(self, image) -> None:
        pass

    def __call__(self, image):
        return np.zeros((0, 26, 2)), np.zeros((0, 26))


def slow_camera_main(config, pose, items, stop, commands=None) -> None:
    from gymvision.live.worker import run_camera

    time.sleep(SLOW_START.get(config.name, 0.0))  # the models load at their own pace in each process
    run_camera(
        config, pose, lambda item: items.put(item, timeout=1.0), stop, estimator=_Estimator(), health_seconds=0.5
    )


def fast_camera_main(config, pose, items, stop, commands=None) -> None:
    """slow_camera_main without the model-loading delay."""
    from gymvision.live.worker import run_camera

    run_camera(
        config, pose, lambda item: items.put(item, timeout=1.0), stop, estimator=_Estimator(), health_seconds=0.5
    )


def crash_front_main(config, pose, items, stop, commands=None) -> None:
    """The front process dies hard while it loads its models (a segfault, the OOM killer): no Python cleanup, no
    item sent. The side one runs as fast_camera_main."""
    import os

    if config.name == "front":
        time.sleep(0.3)
        os._exit(1)
    fast_camera_main(config, pose, items, stop)


def endless_front_main(config, pose, items, stop, commands=None) -> None:
    """The front camera is live (the Pi over `listen:`): it sends until it is told to stop, never ending by itself.
    The side one runs as fast_camera_main."""
    from gymvision.live.worker import CameraHealth

    if config.name != "front":
        fast_camera_main(config, pose, items, stop)
        return
    while not stop.is_set():
        items.put(CameraHealth("front", time.time(), "ok"), timeout=1.0)
        time.sleep(0.01)


def slow_stop_main(config, pose, items, stop, commands=None) -> None:
    """A camera process that takes 6 s to stop (a capture thread's last read, then recorder.close() writing the video
    and meta.json); it writes <record_dir>/closed when done."""
    from pathlib import Path

    stop.wait()
    time.sleep(6.0)
    Path(config.record_dir).mkdir(parents=True, exist_ok=True)
    (Path(config.record_dir) / "closed").write_text("ok")
