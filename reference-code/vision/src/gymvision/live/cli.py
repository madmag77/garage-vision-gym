"""`gymvision record` (and, from Tasks 26 and 29, `events`, `latency` and `live`)."""

from __future__ import annotations

import argparse
import dataclasses
import os
import signal
import sys
import threading
import time
from pathlib import Path

from gymvision.live.frames import CaptureThread
from gymvision.live.record import DEFAULT_RECORDINGS, RECORDINGS_ENV, Recorder, clips_root, recording_dir
from gymvision.live.sources import DEFAULT_SIZE, open_source, parse_controls, parse_size, replay_anchor

COMMANDS = {"record", "events", "latency", "live"}
ROTATIONS = [0, 90, 180, 270]


def _camera_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--side", help="side camera: v4l2:/dev/videoN | file:PATH | rec:DIR:side")
    p.add_argument("--front", help="front camera: v4l2:/dev/videoN | listen:5800 (the Pi connects) | file:PATH | "
                   "rec:DIR:front")  # fmt: skip
    p.add_argument("--side-rotate", type=int, default=90, choices=ROTATIONS, help="clockwise, to upright (default 90)")
    p.add_argument("--front-rotate", type=int, default=90, choices=ROTATIONS, help="clockwise, to upright (default 90)")
    p.add_argument(
        "--side-controls", type=parse_controls, default={}, metavar="NAME=VALUE,...",
        help="v4l2 controls for the webcam, e.g. auto_exposure=1,exposure_time_absolute=40",
    )  # fmt: skip
    p.add_argument("--front-controls", type=parse_controls, default={}, metavar="NAME=VALUE,...",
                   help="v4l2 controls for a front webcam (v4l2: only)")  # fmt: skip
    for camera in ("side", "front"):
        p.add_argument(f"--{camera}-size", type=parse_size, default=DEFAULT_SIZE, metavar="WxH",
                       help="webcam capture size, one of its MJPEG sizes (v4l2: only; default 1920x1080)")  # fmt: skip


def _spot(text: str) -> tuple[float, float]:
    x, _, y = text.partition(",")
    return float(x), float(y)


def add_commands(sub) -> None:
    p = sub.add_parser("record", help="record camera streams with capture timestamps (calibration, replay, tests)")
    _camera_args(p)
    p.add_argument("--seconds", type=float, required=True)
    p.add_argument(
        "-o", "--output", type=Path,
        help=f"recording directory, absolute (default: a new timestamped one under ${RECORDINGS_ENV} or "
        f"{DEFAULT_RECORDINGS})",
    )  # fmt: skip
    p.add_argument("--force", action="store_true", help="allow an output directory inside a git work tree")
    p.add_argument(
        "--wait-for-cameras", type=float, default=0.0, metavar="S",
        help="start timing --seconds only once every camera has delivered a frame (the Pi takes a few seconds to "
        "connect to listen:), waiting at most S seconds (0, the default: time from the start)",
    )  # fmt: skip
    p.add_argument("--countdown", type=int, default=0, metavar="N",
                   help="once the cameras deliver, print a countdown of N seconds before timing --seconds")  # fmt: skip

    p = sub.add_parser("events", help="stub consumer of vision's events (core's endpoint until M3): print and log")
    p.add_argument("--port", type=int, default=8090)
    p.add_argument("--log", type=Path, help="append every event as a JSON line (for `gymvision latency`)")

    p = sub.add_parser("latency", help="rep latency from an events log written by `gymvision events --log`")
    p.add_argument("log", type=Path)
    p.add_argument("--budget-ms", type=float, default=100.0, help="fail if capture -> consumer p95 is above this")

    p = sub.add_parser("live", help="vision-live: count reps live from the cameras (or --simulate)")
    _camera_args(p)
    p.add_argument("--exercise", help="exercise slug to count (with --mode active)")
    p.add_argument("--mode", choices=["off", "watching", "active"], help="default: active with --exercise")
    p.add_argument("--calibration-dir", type=Path, default=Path("/data/gym-app/calibration"))
    p.add_argument("--no-calibration", action="store_true", help="2D side view only")
    p.add_argument("--events", default="-", help="core's events URL, - (stdout, default) or none")
    p.add_argument("--control-port", type=int, default=8091, help="POST /control, GET /health, previews; 0: off")
    p.add_argument("--control-host", default="127.0.0.1", help="address for the control server (default loopback)")
    p.add_argument("--token-env", default="GYM_API_TOKEN", metavar="VAR",
                   help="environment variable holding core's API token (sent with every event)")  # fmt: skip
    p.add_argument("--pose-mode", default="balanced", choices=["lightweight", "balanced", "performance"])
    p.add_argument("--device", default="cuda")
    p.add_argument("--det-min", type=int, default=5)
    p.add_argument("--det-max", type=int, default=10)
    p.add_argument(
        "--pair-wait-ms",
        type=float,
        default=160.0,
        help="how long a side frame waits for its front partner (front frames arrive ~85 ms after capture)",
    )
    p.add_argument("--side-spot", type=_spot, default=(0.5, 0.71), metavar="X,Y", help="lifting spot in the image")
    p.add_argument("--front-spot", type=_spot, default=(0.5, 0.87), metavar="X,Y")
    p.add_argument(
        "--record", nargs="?", const="", metavar="DIR",
        help="also record the raw streams: each start (each change from off) into a new <UTC timestamp>-<n> "
        f"directory under DIR, absolute (no DIR: a new timestamped one under ${RECORDINGS_ENV} or "
        f"{DEFAULT_RECORDINGS})",
    )  # fmt: skip
    p.add_argument("--force", action="store_true", help="allow a --record or --clips directory inside a git work tree")
    p.add_argument("--loop", action="store_true", help="replay files in a loop")
    p.add_argument("--exit-at-end", action="store_true", help="stop when the side source ends (replay)")
    p.add_argument("--simulate", action="store_true", help="the virtual garage instead of cameras (no GPU)")
    p.add_argument("--sim-reps", type=int, default=5)
    p.add_argument("--sim-speed", type=float, default=1.0)
    p.add_argument(
        "--clips", nargs="?", const="", metavar="DIR",
        help="cut per-set clips (core sends record_start / record_stop) under DIR, absolute (no DIR: "
        f"${RECORDINGS_ENV} or {DEFAULT_RECORDINGS})",
    )  # fmt: skip
    p.add_argument("--clip-encoder", default="auto", choices=["auto", "h264_nvenc", "libx264"],
                   help="webcam clip encoder (auto: NVENC if usable, else libx264)")  # fmt: skip
    p.add_argument("--clip-bitrate", type=int, default=8_000_000)
    p.add_argument("--clips-min-free-gb", type=float, default=2.0, metavar="GB",
                   help="refuse a set's clip (an error event) with less free space on the clips disk")  # fmt: skip
    p.add_argument("--sim-loop", action="store_true", help="repeat the simulated set until stopped")


def _record(args: argparse.Namespace) -> int:
    if not args.side and not args.front:
        print("record: give --side and/or --front", file=sys.stderr)
        return 2
    output = recording_dir(args.output, args.force)
    recorders, threads = [], []
    anchor = replay_anchor([args.side, args.front])  # replays keep their recorded offset
    for camera, spec, rotate, controls, size in (
        ("side", args.side, args.side_rotate, args.side_controls, args.side_size),
        ("front", args.front, args.front_rotate, args.front_controls, args.front_size),
    ):
        if not spec:
            continue
        if spec.startswith("listen:"):  # keep the Pi's H.264 as it came: no re-encoding
            rec = Recorder(output, camera, spec, rotate=rotate, kind="packets")
            source = open_source(spec, rotate, on_packet=rec.write_packet, decode=False)
            thread = CaptureThread(source, name=f"record-{camera}")
        else:
            rec = Recorder(output, camera, spec)
            source = open_source(spec, rotate, controls=controls, anchor=anchor, size=size)
            thread = CaptureThread(source, on_frame=rec.write_frame, name=f"record-{camera}")
        recorders.append(rec)
        threads.append(thread)
    for thread in threads:
        thread.start()
    missing: list[str] = []
    with _stop_on_signals() as stop:
        try:
            if args.wait_for_cameras > 0:
                missing = _wait_for_cameras(recorders, threads, args.wait_for_cameras, stop)
            if not missing and not stop.is_set():
                _timed(args.seconds, args.countdown, stop)
        except KeyboardInterrupt:
            pass
    for thread in threads:
        thread.stop()
    for thread in threads:
        thread.join(timeout=5.0)
    for rec, thread in zip(recorders, threads):
        rec.close()
        span = (rec.t_last - rec.t_first) if rec.frames > 1 else 0.0
        fps = (rec.frames - 1) / span if span > 0 else 0.0
        error = f", error: {thread.error}" if thread.error else ""
        stats = getattr(thread.source, "stats", None)
        # the Pi link (clock offset, rtt, seq gaps, reconnects) or the webcam (size, decode errors, reopens)
        label = "link" if rec.kind == "packets" else "source"
        link = f", {label} {stats()}" if callable(stats) else ""
        print(f"{rec.camera}: {rec.frames} frames at {fps:.1f} fps -> {rec.video_path}{error}{link}")
    if missing:
        return 1
    return 0 if all(r.frames > 0 for r in recorders) else 1


def _wait_for_cameras(recorders: list, threads: list, timeout: float, stop: threading.Event) -> list[str]:
    """Wait until every recorder has a frame (a packets recorder: from the first keyframe), at most `timeout` seconds
    or until `stop`. Returns the cameras still without one (empty: all deliver); a camera whose capture thread ended
    is not waited for."""
    print(f"record: waiting up to {timeout:g} s for {' and '.join(r.camera for r in recorders)}", flush=True)
    deadline = time.monotonic() + timeout
    while True:
        missing = [r.camera for r in recorders if r.frames == 0]
        dead = [r.camera for r, th in zip(recorders, threads) if r.frames == 0 and not th.is_alive()]
        if not missing:
            return []
        if dead or stop.is_set() or time.monotonic() >= deadline:
            why = "its capture ended" if dead else "stopped" if stop.is_set() else f"none after {timeout:g} s"
            print(f"record: no frames from {', '.join(missing)} ({why}); not recording", file=sys.stderr, flush=True)
            return missing
        stop.wait(0.1)


def _timed(seconds: float, countdown: int, stop: threading.Event) -> None:
    """The recording's own time: an optional countdown, then `seconds` with a line every 10 s; `stop` ends it early."""
    for n in range(countdown, 0, -1):
        print(f"record: recording starts in {n} s", flush=True)
        if stop.wait(1.0):
            return
    print(f"record: RECORDING for {seconds:g} s", flush=True)
    end = time.monotonic() + seconds
    while (left := end - time.monotonic()) > 0:
        if stop.wait(min(left, 10.0)):
            return
        left = end - time.monotonic()
        if left > 0.5:
            print(f"record: {left:.0f} s left", flush=True)
    print("record: done", flush=True)


class _stop_on_signals:
    """An Event set by SIGTERM or SIGHUP (systemd stop, a closed terminal) while in the block, so they end a
    recording like Ctrl-C: sources stopped, video closed, meta.json written. Only in the main thread."""

    SIGNALS = tuple(getattr(signal, name) for name in ("SIGTERM", "SIGHUP") if hasattr(signal, name))

    def __enter__(self) -> threading.Event:
        self.event, self._previous = threading.Event(), {}
        if threading.current_thread() is threading.main_thread():
            for sig in self.SIGNALS:
                self._previous[sig] = signal.signal(sig, lambda signum, frame: self.event.set())
        return self.event

    def __exit__(self, *exc) -> None:
        for sig, handler in self._previous.items():
            signal.signal(sig, handler)


def _events(args: argparse.Namespace) -> int:
    import json
    import threading

    from gymvision.live.events import EVENTS_PATH, format_event, serve_events

    lock = threading.Lock()
    log = open(args.log, "a") if args.log else None

    def on_event(event: dict) -> None:
        with lock:
            print(format_event(event), flush=True)
            if log is not None:
                log.write(json.dumps(event) + "\n")
                log.flush()

    server = serve_events(args.port, on_event)
    print(f"listening on :{args.port}{EVENTS_PATH} (Ctrl-C to stop)", flush=True)
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        pass
    finally:
        server.shutdown()
        server.server_close()
        if log is not None:
            log.close()
    return 0


def _latency(args: argparse.Namespace) -> int:
    import json

    from gymvision.live.events import latency_summary

    events = [json.loads(line) for line in args.log.read_text().splitlines() if line.strip()]
    s = latency_summary(events)
    if not s["reps"]:
        print(f"{args.log}: no rep events")
        return 1

    def ms(v):
        return "n/a" if v is None else f"{v:.0f} ms"

    print(
        f"{args.log}: {s['reps']} reps; capture -> emitted p50 {ms(s['emit_p50_ms'])} p95 {ms(s['emit_p95_ms'])}; "
        f"capture -> consumer p50 {ms(s['e2e_p50_ms'])} p95 {ms(s['e2e_p95_ms'])} max {ms(s['e2e_max_ms'])} "
        f"(budget p95 {args.budget_ms:.0f} ms)"
    )
    p95 = s["e2e_p95_ms"] if s["e2e_p95_ms"] is not None else s["emit_p95_ms"]
    return 0 if p95 <= args.budget_ms else 1


def _live(args: argparse.Namespace) -> int:
    import signal
    import threading

    from gymvision.calib.store import load_active
    from gymvision.exercises import load_exercises
    from gymvision.fusion.synthetic import front_camera, side_camera
    from gymvision.live.app import LiveApp
    from gymvision.live.control import serve_control
    from gymvision.live.coordinator import Coordinator
    from gymvision.live.events import make_sink
    from gymvision.live.simulate import sim_spec, simulate_camera_main
    from gymvision.live.worker import CameraConfig, PoseConfig, camera_process_main
    from gymvision.models import prefetch_models

    exercises = load_exercises()
    record = None if args.record is None else str(recording_dir(Path(args.record) if args.record else None, args.force))
    pose = PoseConfig(args.pose_mode, args.device, args.det_min, args.det_max)
    clips = None if args.clips is None else str(clips_root(Path(args.clips) if args.clips else None, args.force))
    prepare = None
    if args.simulate:

        def prepare(cams: list[CameraConfig]) -> list[CameraConfig]:
            # the simulated set starts 3 s after the cameras are switched on (spawned workers need a moment)
            spec = sim_spec(args.sim_reps, args.sim_speed, time.time() + 3.0, loop=args.sim_loop)
            return [dataclasses.replace(c, source=spec) for c in cams]

        cams = [CameraConfig("side", "sim:"), CameraConfig("front", "sim:")]
        cameras, front_offset = {"side": side_camera(), "front": front_camera()}, 0.0
        target, prefetch = simulate_camera_main, None
    else:
        if not args.side:
            print("live: --side is required (or --simulate)", file=sys.stderr)
            return 2
        # replays start together from one recorded epoch once both processes are ready (worker.ReplayStart)
        epoch = replay_anchor([args.side, args.front]).recorded

        def replay_from(spec: str) -> float | None:
            return epoch if spec.startswith(("rec:", "file:")) else None

        cams = [CameraConfig("side", args.side, args.side_rotate, args.side_spot, args.side_controls,
                             size=args.side_size, record_dir=record, loop=args.loop,
                             replay_from=replay_from(args.side), clips_dir=clips,
                             clip_encoder=args.clip_encoder, clip_bitrate=args.clip_bitrate,
                             clips_min_free_gb=args.clips_min_free_gb)]  # fmt: skip
        if args.front:
            cams.append(CameraConfig("front", args.front, args.front_rotate, args.front_spot, args.front_controls,
                                     size=args.front_size, record_dir=record, loop=args.loop,
                                     replay_from=replay_from(args.front), clips_dir=clips,
                                     clip_encoder=args.clip_encoder, clip_bitrate=args.clip_bitrate,
                                     clips_min_free_gb=args.clips_min_free_gb))  # fmt: skip
        cal = None if args.no_calibration or not args.calibration_dir.exists() else load_active(args.calibration_dir)
        cameras = cal.cameras() if cal is not None and args.front else None
        front_offset = cal.time_offset_s.get("front", 0.0) if cal is not None else 0.0
        if cameras is None:
            print("live: no calibration (or no front camera): counting from the side view only", file=sys.stderr)
        target, prefetch = camera_process_main, (lambda: prefetch_models(args.pose_mode))
    token = os.environ.get(args.token_env) or None
    if args.events.startswith("http") and token is None:
        print(f"live: ${args.token_env} is not set: core will refuse the events (401)", file=sys.stderr)
    sink = make_sink(args.events, token=token)
    coord = Coordinator(exercises, sink, cameras=cameras, front_offset=front_offset,
                        pair_wait=args.pair_wait_ms / 1000)  # fmt: skip
    app = LiveApp(cams, pose, coord, worker_target=target, prefetch=prefetch, exit_at_end=args.exit_at_end,
                  prepare=prepare)  # fmt: skip
    mode = args.mode or ("active" if args.exercise else "watching")
    app.submit({"mode": mode, "exercise": args.exercise})
    server = serve_control(app, args.control_port, host=args.control_host) if args.control_port else None
    stop = threading.Event()
    handlers = {sig: signal.signal(sig, lambda *_: stop.set()) for sig in (signal.SIGINT, signal.SIGTERM)}
    try:
        app.run(stop)
    finally:
        for sig, previous in handlers.items():  # put them back: main() also runs inside tests
            signal.signal(sig, previous)
        if server is not None:
            server.shutdown()
            server.server_close()
        sink.close()
    state = coord.state()
    last = coord.last_rep  # the last rep event: survives the set reset that ends a replay
    reps = last["count"] if last else 0
    by_side = last.get("count_by_side") if last else None
    per_side = f" (L {by_side['left']} / R {by_side['right']})" if by_side else ""
    print(
        f"live: {reps} reps{per_side} in set {last['set'] if last else '-'}, "
        f"pairing {state['pairing']['pair_rate']:.0%}, "
        f"frames by source {state['sources']}, events {state['events']}",
        file=sys.stdout,
    )
    return 0


def run(args: argparse.Namespace) -> int:
    if args.command == "record":
        return _record(args)
    if args.command == "events":
        return _events(args)
    if args.command == "latency":
        return _latency(args)
    if args.command == "live":
        return _live(args)
    return 2
