"""A simulated session: the virtual garage's two cameras watching a squat set, as the pose frames the camera
processes would send. Drives the coordinator tests and `gymvision live --simulate` (no GPU, no cameras)."""

from __future__ import annotations

import math
import queue
import time

import numpy as np

from gymvision.fusion.synthetic import LEFT_SIDE, front_camera, observe, side_camera, squat_pose
from gymvision.live.clips import ClipDone
from gymvision.live.frames import PoseFrame
from gymvision.live.preview import render_preview
from gymvision.live.worker import CameraHealth, Preview

SIM_FPS = 30.0
FRONT_PHASE_S = 0.011  # the front sensor runs out of phase with the side camera
LATENCY_S = {"side": 0.045, "front": 0.06}  # capture -> pose done, like the box measurements


def knee_profile(reps: int, rep_s: float = 2.4, rest_s: float = 1.5, lead_s: float = 1.0, tail_s: float = 16.0):
    """(duration, knee(t)): standing at 175 degrees, `reps` smooth squats to 80 degrees, then standing for tail_s
    (long enough for the squat's 15 s set end)."""
    period = rep_s + rest_s

    def knee(t: float) -> float:
        u = t - lead_s
        if u < 0 or u >= reps * period or u % period >= rep_s:
            return 175.0
        return 175.0 - 95.0 * 0.5 * (1 - math.cos(2 * math.pi * (u % period) / rep_s))

    return lead_s + reps * period + tail_s, knee


def simulated_pose_frames(
    reps: int = 5,
    t0: float = 1000.0,
    fps: float = SIM_FPS,
    noise_px: float = 1.5,
    seed: int = 0,
    front_gap: tuple[float, float] | None = None,
    front_offset_s: float = 0.0,
) -> list[PoseFrame]:
    """Both cameras' PoseFrames in arrival order. The side camera sees the lifter's left side poorly (hidden);
    front frames stamp front_offset_s early (what the calibration's time offset corrects); none arrive in
    front_gap (seconds from t0)."""
    cams = {"side": side_camera(), "front": front_camera()}
    duration, knee = knee_profile(reps)
    rng = np.random.default_rng(seed)
    out = []
    for i in range(int(duration * fps)):
        for name in ("side", "front"):
            rel = i / fps + (FRONT_PHASE_S if name == "front" else 0.0)
            if name == "front" and front_gap and front_gap[0] <= rel < front_gap[1]:
                continue
            kps = observe(
                cams[name], squat_pose(knee(rel)), noise_px=noise_px, rng=rng,
                low=LEFT_SIDE if name == "side" else (),
            )  # fmt: skip
            t = t0 + rel - (front_offset_s if name == "front" else 0.0)
            w, h = cams[name].size
            out.append(PoseFrame(name, i, t, t0 + rel + LATENCY_S[name], kps, w, h, i % 5 == 0, 5, 0))
    out.sort(key=lambda f: f.t_pose_done)
    return out


SIM_REST_S = 12.0  # between looped sets: longer than vision's 8 s set gap


def sim_spec(reps: int, speed: float, t0: float, loop: bool = False) -> str:
    return f"sim:{reps}:{speed:g}:{t0:.3f}" + (":loop" if loop else "")


def _parse(spec: str) -> tuple[int, float, float, bool]:
    parts = spec.split(":")
    return int(parts[1]), float(parts[2]), float(parts[3]), len(parts) > 4 and parts[4] == "loop"


def _answer(commands, camera: str, items, wait: float = 0.0) -> None:
    """The simulator has no video: every record_stop is answered with an empty clip. wait: how long to wait for a
    command still on its way (a record_stop sent just before `off`)."""
    if commands is None:
        return
    while True:
        try:
            command = commands.get(timeout=wait) if wait > 0 else commands.get_nowait()
        except queue.Empty:
            return
        if command.get("command") == "record_stop" and not command.get("discard"):
            items.put(ClipDone(camera, command["clip"], "empty", message="simulated camera: nothing recorded"))
        elif command.get("command") == "record_stop":
            items.put(ClipDone(camera, command["clip"], "discarded"))


def simulate_camera_main(config, pose, items, stop, commands=None) -> None:
    """multiprocessing target standing in for camera_process_main: config.source is sim_spec(...). Frames are sent
    when due (t_pose_done), `speed` times faster than real time if speed > 1 (their stamps stay in simulated time).
    With loop, the set repeats SIM_REST_S after it ends, until stopped; both cameras compute the same schedule
    from t0, so they stay paired."""
    reps, speed, t0, loop = _parse(config.source)
    items.put(CameraHealth(config.name, time.time(), "ok", fps=SIM_FPS, det_every=5))
    while True:
        everything = simulated_pose_frames(reps, t0=t0)
        frames = [f for f in everything if f.camera == config.name]
        blank = np.zeros((frames[0].height, frames[0].width, 3), np.uint8)
        for i, f in enumerate(frames):
            due = t0 + (f.t_pose_done - t0) / speed
            while (wait := due - time.time()) > 0:
                _answer(commands, config.name, items)
                if stop.wait(min(wait, 0.05)):
                    _answer(commands, config.name, items, wait=0.2)  # as run_camera does on its way out
                    return
            items.put(f)
            if i % 3 == 0:
                items.put(Preview(config.name, f.t, render_preview(blank, f.kps, config.preview_height)))
        _answer(commands, config.name, items)
        if not loop:
            break
        end = max(f.t_pose_done for f in everything)
        t0 = t0 + (end - t0) / speed + SIM_REST_S
    items.put(CameraHealth(config.name, time.time(), "stopped", message="simulation ended"))
