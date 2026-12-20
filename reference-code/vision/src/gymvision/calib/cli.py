"""`gymvision board` and `gymvision calibrate intrinsics|extrinsics|timesync|check|show`."""

from __future__ import annotations

import argparse
import dataclasses
from collections.abc import Iterable, Iterator
from pathlib import Path

import cv2
import numpy as np

from gymvision.calib.board import PAPER_BOARDS, BoardSpec, save_board, save_tiled_board
from gymvision.calib.extrinsics import calibrate_extrinsics
from gymvision.calib.intrinsics import MODELS, Intrinsics, calibrate_intrinsics, check_intrinsics, detect_charuco
from gymvision.calib.moved import check_camera_moved
from gymvision.calib.store import activate, build_calibration, load_active
from gymvision.calib.timesync import estimate_time_offset
from gymvision.keypoints import KP
from gymvision.live.frames import Frame
from gymvision.live.record import iter_recording
from gymvision.live.sources import DEFAULT_SIZE, parse_size
from gymvision.models import prefetch_models

COMMANDS = {"board", "calibrate"}
DEFAULT_CALIB_DIR = Path("/data/gym-app/calibration")
MIN_TIMESYNC_CORR = 0.6
DEFAULT_MODEL = {"side": "standard", "front": "rational"}
ROTATIONS = [0, 90, 180, 270]


def _squares(text: str) -> tuple[int, int]:
    x, _, y = text.lower().partition("x")
    return int(x), int(y)


def _board_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--paper", default="A4", choices=sorted(PAPER_BOARDS), help="sheet the board is printed on")
    p.add_argument("--squares", type=_squares, help="squares across x down (default: the paper's, 4x6 on A4)")
    p.add_argument("--square-mm", type=float, help="the printed square as measured (default: the paper's, 40 on A4)")


def _spec(args: argparse.Namespace) -> BoardSpec:
    """The board as printed: the paper's layout, the measured square (the markers scale with it)."""
    spec = BoardSpec.for_paper(args.paper, args.square_mm)
    if args.squares:
        spec = dataclasses.replace(spec, squares_x=args.squares[0], squares_y=args.squares[1])
    return spec


def add_commands(sub) -> None:
    p = sub.add_parser("board", help="write the printable ChArUco board: one exact-size page (PDF + PNG), A4 default")
    p.add_argument("-o", "--output", type=Path, required=True, help="PDF path; the PNG is written next to it")
    p.add_argument(
        "--tile",
        action="store_true",
        help="print a bigger board across sheets of --paper (needs --squares, --square-mm)",
    )
    _board_args(p)

    p = sub.add_parser("calibrate", help="camera calibration from recordings (see vision/README.md)")
    csub = p.add_subparsers(dest="calib_command", required=True)

    q = csub.add_parser("intrinsics", help="lens calibration of one camera from a recording of the board")
    q.add_argument("recording", type=Path)
    q.add_argument("--camera", required=True, choices=["side", "front"])
    q.add_argument("--every", type=int, default=10, help="use every Nth frame (default 10)")
    q.add_argument("--model", choices=sorted(MODELS), help="lens model (default: standard side, rational front)")
    _board_args(q)
    q.add_argument("-o", "--output", type=Path, required=True)

    q = csub.add_parser("extrinsics", help="camera positions from a recording of the board seen by both cameras")
    q.add_argument("recording", type=Path)
    q.add_argument("--side-intrinsics", type=Path, required=True)
    q.add_argument("--front-intrinsics", type=Path, required=True)
    q.add_argument("--every", type=int, default=5, help="use every Nth frame pair (default 5)")
    q.add_argument("--max-dt", type=float, default=0.017, help="max seconds between paired frames")
    q.add_argument("--empty-seconds", type=float, default=2.0, help="reference frames: this far in (scene empty)")
    q.add_argument("--calib-dir", type=Path, default=DEFAULT_CALIB_DIR)
    q.add_argument("--activate", action="store_true", help="make it the active calibration if it passes")
    _board_args(q)

    q = csub.add_parser("timesync", help="camera-to-camera time offset from an arm wave (runs pose: GPU)")
    q.add_argument("recording", type=Path)
    q.add_argument("--joint", default="right_wrist", choices=sorted(KP))
    q.add_argument("--mode", default="balanced", choices=["lightweight", "balanced", "performance"])
    q.add_argument("--device", default="cuda")
    q.add_argument("--calib-dir", type=Path, default=DEFAULT_CALIB_DIR)
    q.add_argument("--activate", action="store_true")

    q = csub.add_parser("check", help="compare live frames with the calibration's reference frames")
    q.add_argument("--side", required=True, help="side source spec (as for `gymvision live`)")
    q.add_argument("--front", required=True, help="front source spec")
    q.add_argument("--side-rotate", type=int, default=90, choices=ROTATIONS)
    q.add_argument("--front-rotate", type=int, default=90, choices=ROTATIONS)
    for camera in ("side", "front"):
        q.add_argument(f"--{camera}-size", type=parse_size, default=DEFAULT_SIZE, metavar="WxH",
                       help="webcam capture size, as for `gymvision live` (v4l2: only; default 1920x1080)")  # fmt: skip
    q.add_argument("--warmup-frames", type=int, default=15, help="frames to skip while exposure settles")
    q.add_argument("--timeout", type=float, default=20.0, help="seconds to wait for each camera's frames")
    q.add_argument("--calib-dir", type=Path, default=DEFAULT_CALIB_DIR)

    q = csub.add_parser("show", help="print the active calibration")
    q.add_argument("--calib-dir", type=Path, default=DEFAULT_CALIB_DIR)


def _verdict(problems: list[str]) -> str:
    return "PASS" if not problems else "FAIL: " + "; ".join(problems)


def _tiled_board(args: argparse.Namespace) -> int:
    if not (args.squares and args.square_mm):
        raise ValueError("--tile needs both --squares (e.g. 6x6) and --square-mm (e.g. 85)")
    spec = _spec(args)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    pdf, pngs, layout = save_tiled_board(spec, args.output, args.paper)
    print(
        f"{pdf}: {layout.sheets} {args.paper} sheets, {layout.sheets_x} across x {layout.sheets_y} down; "
        f"{spec.squares_x}x{spec.squares_y} squares of {spec.square_mm:g} mm, assembled "
        f"{layout.width_mm:g} x {layout.height_mm:g} mm"
    )
    for png in pngs:
        print(f"{png}: the same sheet as an image")
    print(
        "Print at 100% (actual size, no 'fit to page') and check the ruler on a sheet measures 100 mm. Cut along "
        "the marks on the inner edges, butt the sheets together and glue them flat on a rigid board. Measure "
        "across all the squares in both directions and along both diagonals (the diagonals should be equal). "
        f"Give `calibrate` --squares {spec.squares_x}x{spec.squares_y} and --square-mm = the measured width / "
        f"{spec.squares_x}."
    )
    return 0


def _board(args: argparse.Namespace) -> int:
    if args.tile:
        return _tiled_board(args)
    spec = _spec(args)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    pdf, png, (w_mm, h_mm) = save_board(spec, args.output, args.paper)
    print(
        f"{pdf}: {args.paper} page {w_mm:.1f} x {h_mm:.1f} mm; {spec.squares_x}x{spec.squares_y} squares of "
        f"{spec.square_mm:g} mm (markers {spec.marker_mm:g} mm, {spec.dictionary}) and a 100 mm scale-check ruler"
    )
    print(f"{png}: the same page as an image")
    print(
        "Print at 100% (actual size, no 'fit to page') on ONE sheet and glue it flat on rigid board (no seams). "
        "Check the ruler measures 100 mm, then measure one square: if it is not exactly the size above, pass the "
        "measured size to `calibrate` with --square-mm."
    )
    return 0


def _intrinsics(args: argparse.Namespace) -> int:
    spec = _spec(args)
    detections, size, frames = [], None, 0
    for i, frame in enumerate(iter_recording(args.recording, args.camera)):
        frames += 1
        size = (frame.image.shape[1], frame.image.shape[0])
        if i % args.every == 0 and (found := detect_charuco(frame.image, spec)) is not None:
            detections.append(found)
    if size is None:
        raise ValueError(f"{args.recording}: no {args.camera} frames")
    model = args.model or DEFAULT_MODEL[args.camera]
    intr = calibrate_intrinsics(args.camera, detections, spec, size, model)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    intr.save(args.output)
    problems = check_intrinsics(intr)
    print(
        f"{args.camera}: {intr.views} board views of {frames} frames, rms {intr.rms_px:.2f} px, "
        f"coverage {intr.coverage:.0%}, f = {intr.K[0, 0]:.0f} px, model {model} -> {args.output}"
    )
    print(_verdict(problems))
    return 0 if not problems else 1


def paired_frames(side: Iterable[Frame], front: Iterable[Frame], max_dt: float) -> Iterator[tuple[Frame, Frame]]:
    """Side frames with the front frame closest in time, at most max_dt apart (both streams in time order)."""
    front_it = iter(front)
    prev, cur = None, next(front_it, None)
    for s in side:
        while cur is not None and cur.t <= s.t:
            prev, cur = cur, next(front_it, None)
        best = min((f for f in (prev, cur) if f is not None), key=lambda f: abs(f.t - s.t), default=None)
        if best is not None and abs(best.t - s.t) <= max_dt:
            yield s, best


def _reference_frame(recording: Path, camera: str, seconds: float) -> np.ndarray:
    image, t0 = None, None
    for frame in iter_recording(recording, camera):
        t0 = frame.t if t0 is None else t0
        image = frame.image
        if frame.t - t0 >= seconds:
            break
    if image is None:
        raise ValueError(f"{recording}: no {camera} frames")
    return image


def _extrinsics(args: argparse.Namespace) -> int:
    spec = _spec(args)
    side, front = Intrinsics.load(args.side_intrinsics), Intrinsics.load(args.front_intrinsics)
    pairs = []
    stream = paired_frames(iter_recording(args.recording, "side"), iter_recording(args.recording, "front"), args.max_dt)
    for i, (fs, ff) in enumerate(stream):
        if i % args.every:
            continue
        ds = detect_charuco(fs.image, spec)
        df = detect_charuco(ff.image, spec)
        if ds is not None and df is not None:
            pairs.append((ds, df))
    ext = calibrate_extrinsics(side, front, pairs, spec)
    cal = build_calibration(side, front, ext, spec)
    args.calib_dir.mkdir(parents=True, exist_ok=True)
    refs = {}
    for camera in ("side", "front"):
        name = f"calibration-{cal.id}.{camera}.jpg"
        cv2.imwrite(str(args.calib_dir / name), _reference_frame(args.recording, camera, args.empty_seconds))
        refs[camera] = name
    cal = dataclasses.replace(cal, reference_images=refs)
    path = cal.save(args.calib_dir)
    front_cam = cal.cameras()["front"]
    print(
        f"{path}: {ext.pairs} board pairs, stereo rms {ext.rms_px:.2f} px; front camera at "
        f"{np.round(front_cam.center, 2).tolist()} m from the side camera ({np.linalg.norm(front_cam.center):.2f} m)"
    )
    print(_verdict(list(cal.problems)))
    if cal.passed and args.activate:
        activate(args.calib_dir, path)
        print(f"active: {path.name}")
    return 0 if cal.passed else 1


def _estimator(args: argparse.Namespace):
    from gymvision.pose import RtmlibEstimator

    return RtmlibEstimator(mode=args.mode, device=args.device)


def _joint_track(recording: Path, camera: str, args: argparse.Namespace) -> tuple[np.ndarray, np.ndarray]:
    """(capture times, the joint's height in the image: -y, NaN when not seen) of the main person, per frame."""
    from gymvision.pose import select_main_person

    estimator = _estimator(args)
    j = KP[args.joint]
    ts, ys = [], []
    for frame in iter_recording(recording, camera):
        person = select_main_person(*estimator(frame.image))
        ts.append(frame.t)
        ys.append(-person[j, 1] if person is not None and person[j, 2] >= 0.3 else np.nan)
    return np.array(ts), np.array(ys)


def _timesync(args: argparse.Namespace) -> int:
    cal = load_active(args.calib_dir)
    if cal is None:
        raise ValueError(f"no active calibration in {args.calib_dir}; run `calibrate extrinsics --activate` first")
    prefetch_models(args.mode)
    t_side, y_side = _joint_track(args.recording, "side", args)
    t_front, y_front = _joint_track(args.recording, "front", args)
    offset, corr = estimate_time_offset(t_side, y_side, t_front, y_front)
    ms = abs(offset) * 1000
    relation = "behind" if offset >= 0 else "ahead of"
    print(
        f"the front camera's clock is {ms:.1f} ms {relation} the side camera's: a moment the side stamps t, the "
        f"front stamps t {'-' if offset >= 0 else '+'} {ms:.1f} ms (correlation {corr:.2f}); "
        f"{offset:+.4f} s is added to front times"
    )
    if corr < MIN_TIMESYNC_CORR:
        print(f"FAIL: correlation below {MIN_TIMESYNC_CORR}; wave the {args.joint} arm in view of both cameras")
        return 1
    new = cal.with_time_offset("front", round(offset, 4))
    path = new.save(args.calib_dir)
    print(f"{path}: time_offset_s.front = {new.time_offset_s['front']:+.4f}")
    if args.activate:
        activate(args.calib_dir, path)
        print(f"active: {path.name}")
    return 0


def _grab(
    spec: str, rotate: int, warmup: int, timeout: float = 20.0, size: tuple[int, int] | None = None
) -> np.ndarray:
    """A frame after `warmup` frames; ValueError when the source gives no frame within `timeout` seconds (a Pi that
    never connects, a webcam that is unplugged or cannot give `size`)."""
    import threading

    from gymvision.live.sources import open_source

    source = open_source(spec, rotate, size=size)
    expired = threading.Event()

    def give_up() -> None:
        expired.set()
        source.close()

    timer = threading.Timer(timeout, give_up)
    timer.start()
    try:
        image = None
        for i, frame in enumerate(source):
            image = frame.image
            if i >= warmup or expired.is_set():
                break
        if image is None:
            raise ValueError(f"{spec}: no frame within {timeout:g} s" if expired.is_set() else f"{spec}: no frames")
        return image
    finally:
        timer.cancel()
        source.close()


def _check(args: argparse.Namespace) -> int:
    cal = load_active(args.calib_dir)
    if cal is None or not cal.reference_images:
        raise ValueError(f"no active calibration with reference frames in {args.calib_dir}")
    moved = False
    for camera, spec, rotate, size in (
        ("side", args.side, args.side_rotate, args.side_size),
        ("front", args.front, args.front_rotate, args.front_size),
    ):
        reference = cv2.imread(str(args.calib_dir / cal.reference_images[camera]))
        check = check_camera_moved(reference, _grab(spec, rotate, args.warmup_frames, args.timeout, size))
        if check.moved is None:
            print(f"{camera}: can't tell ({check.matches} matching features); is the light on?")
        else:
            state = "MOVED: recalibrate" if check.moved else "ok"
            print(f"{camera}: {state} (moved up to {check.shift_px:.1f} px, rotation {check.rotation_deg:+.2f} deg)")
            moved |= check.moved
    return 1 if moved else 0


def _show(args: argparse.Namespace) -> int:
    cal = load_active(args.calib_dir)
    if cal is None:
        print(f"no active calibration in {args.calib_dir}")
        return 1
    print(f"{cal.id} (created {cal.created_at}): {_verdict(list(cal.problems))}")
    for name, intr in cal.intrinsics.items():
        print(f"  {name}: {intr.model} lens, f = {intr.K[0, 0]:.0f} px, rms {intr.rms_px:.2f} px, {intr.views} views")
    front = cal.cameras()["front"]
    print(
        f"  front camera at {np.round(front.center, 2).tolist()} m (x right, y forward, z up from the side camera), "
        f"stereo rms {cal.extrinsics_rms_px:.2f} px from {cal.pairs} pairs"
    )
    print(f"  time offset: front {cal.time_offset_s['front'] * 1000:+.1f} ms")
    return 0


def run(args: argparse.Namespace) -> int:
    if args.command == "board":
        return _board(args)
    handlers = {
        "intrinsics": _intrinsics, "extrinsics": _extrinsics, "timesync": _timesync, "check": _check, "show": _show,
    }  # fmt: skip
    return handlers[args.calib_command](args)
