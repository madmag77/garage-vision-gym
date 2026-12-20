"""`gymvision` command line."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np

from gymvision.calib import cli as calib_cli
from gymvision.exercises import load_exercises
from gymvision.golden import DEFAULT_MANIFEST, accuracy, evaluate, load_manifest, passes_targets
from gymvision.keypoints import KeypointSequence
from gymvision.live import cli as live_cli
from gymvision.pipeline import count_reps

MODES = ["lightweight", "balanced", "performance"]
ROTATE_HELP = "extra clockwise rotation on top of the phone's rotation metadata, which is always applied"
GPU_MODULES = ("rtmlib", "onnxruntime")
GPU_HINT = "run this inside the GPU image (or install the 'gpu' extra: rtmlib + onnxruntime-gpu)"
DET_EVERY_HELP = (
    "run the person detector every N frames and track people from the last pose in between (1 = every frame)"
)


def _positive_int(text: str) -> int:
    value = int(text)
    if value < 1:
        raise argparse.ArgumentTypeError(f"must be >= 1, got {value}")
    return value


def _positive_float(text: str) -> float:
    value = float(text)
    if not value > 0:  # also rejects NaN
        raise argparse.ArgumentTypeError(f"must be > 0, got {text}")
    return value


def _non_negative_int(text: str) -> int:
    value = int(text)
    if value < 0:
        raise argparse.ArgumentTypeError(f"must be >= 0, got {value}")
    return value


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="gymvision")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("extract", help="run pose on a video and save keypoints as JSON")
    p.add_argument("video", type=Path)
    p.add_argument("-o", "--output", type=Path, required=True)
    p.add_argument("--rotate", type=int, default=0, choices=[0, 90, 180, 270], help=ROTATE_HELP)
    p.add_argument("--mode", default="balanced", choices=MODES)
    p.add_argument("--device", default="cuda")
    p.add_argument("--det-every", type=_positive_int, default=1, metavar="N", help=DET_EVERY_HELP)

    p = sub.add_parser("count", help="count reps in a keypoint fixture")
    p.add_argument("fixture", type=Path)
    p.add_argument("--exercise", required=True)
    p.add_argument("--live", action="store_true", help="count frame by frame with the live counter (sets, events)")

    p = sub.add_parser("golden", help="evaluate the golden set")
    p.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)

    p = sub.add_parser("overlay", help="render skeleton + rep count over a video")
    p.add_argument("video", type=Path)
    p.add_argument("fixture", type=Path)
    p.add_argument("--exercise", required=True)
    p.add_argument("-o", "--output", type=Path, required=True)
    p.add_argument("--rotate", type=int, default=0, choices=[0, 90, 180, 270], help=ROTATE_HELP)

    p = sub.add_parser("bench", help="pose throughput with N parallel streams")
    p.add_argument("video", type=Path)
    p.add_argument("--streams", type=_positive_int, default=2)
    p.add_argument("--seconds", type=_positive_float, default=30.0)
    p.add_argument("--no-realtime", dest="realtime", action="store_false")
    p.add_argument("--mode", default="balanced", choices=MODES)
    p.add_argument("--device", default="cuda")
    p.add_argument("--det-every", type=_positive_int, default=1, metavar="N", help=DET_EVERY_HELP)
    p.add_argument("--rotate", type=int, default=0, choices=[0, 90, 180, 270], help=ROTATE_HELP)
    p.add_argument("--fps", type=_positive_float, default=30.0, help="feed each stream at this rate and gate at it")
    p.add_argument(
        "--max-side", type=_non_negative_int, default=1920, help="downscale so the long side is at most this (0 = off)"
    )

    p = sub.add_parser("models", help="download the pose models into the cache (once, before starting streams)")
    p.add_argument("--mode", default="balanced", choices=MODES)

    p = sub.add_parser(
        "lab-report",
        help="how each signal moves in a `gymvision record` recording of a new exercise: ranges, cycles, thresholds",
    )
    p.add_argument("recording", type=Path, help="the recording directory (side.*, front.*)")
    p.add_argument("--cameras", default="side,front", help="cameras to analyse (default side,front)")
    p.add_argument("--side-spot", type=live_cli._spot, default=(0.5, 0.71), metavar="X,Y",
                   help="lifting spot in the side image, as for `live` (GYM_VISION_ARGS)")  # fmt: skip
    p.add_argument("--front-spot", type=live_cli._spot, default=(0.5, 0.87), metavar="X,Y")
    p.add_argument("--mode", default="balanced", choices=MODES)
    p.add_argument("--device", default="cuda")
    p.add_argument("--repose", action="store_true",
                   help="run pose again even if <camera>.keypoints.json.gz is in the recording")  # fmt: skip

    calib_cli.add_commands(sub)
    live_cli.add_commands(sub)
    return parser


def _lab_report(args: argparse.Namespace) -> int:
    """Pose once per camera (kept as <camera>.keypoints.json.gz next to the video, so a second report is instant and
    the keypoints can be copied off the box without any video), then the report of gymvision.lab."""
    from gymvision.lab import analyze_keypoints, format_report, lab_keypoints, suggestions
    from gymvision.live.record import recording_meta

    cameras = [c for c in args.cameras.split(",") if c]
    unknown = [c for c in cameras if c not in ("side", "front")]
    if unknown or not cameras:
        print(f"lab-report: --cameras takes side and/or front, got {args.cameras!r}", file=sys.stderr)
        return 2
    present = [c for c in cameras if (args.recording / f"{c}.meta.json").exists()]
    if not present:
        print(f"lab-report: no {' or '.join(cameras)} recording in {args.recording}", file=sys.stderr)
        return 2
    metas = {c: recording_meta(args.recording, c) for c in present}
    t0 = min((m["t_first"] for m in metas.values() if m.get("t_first") is not None), default=0.0)
    estimator = None
    for camera in present:
        cache = args.recording / f"{camera}.keypoints.json.gz"
        spot = args.side_spot if camera == "side" else args.front_spot
        seq = KeypointSequence.load(cache) if cache.exists() and not args.repose else None
        if seq is not None and (seq.meta or {}).get("spot") not in (None, list(spot)):
            print(f"lab-report: {camera}: the kept keypoints tracked from spot {seq.meta['spot']}, not {list(spot)}: "
                  "running pose again", file=sys.stderr)  # fmt: skip
            seq = None
        if seq is None:
            if estimator is None:
                from gymvision.pose import RtmlibEstimator

                estimator = RtmlibEstimator(mode=args.mode, device=args.device)
            seq = lab_keypoints(args.recording, camera, estimator, spot, t0)
            seq.meta = {"mode": args.mode, "spot": list(spot), "t0": t0}
            try:
                seq.save(cache)
            except OSError as exc:
                print(f"lab-report: keypoints not kept ({exc})", file=sys.stderr)
        detected = int((~np.isnan(seq.kps).all(axis=(1, 2))).sum())
        print(f"{camera}: {len(seq)} frames over {seq.t[-1] - seq.t[0]:.1f} s, lifter found in {detected}")
        reports = analyze_keypoints(seq)
        print(format_report(camera, reports, suggestions(reports)))
        print()
    print("Thresholds are suggested from the side camera only: exercises.yaml counts from its view (or 3D).")
    return 0


def _missing_gpu_module(exc: BaseException) -> str | None:
    """'rtmlib' / 'onnxruntime' if `exc` is (or, from a bench worker, reports) that import failing."""
    if isinstance(exc, ImportError) and exc.name:
        root = exc.name.split(".")[0]
        return root if root in GPU_MODULES else None
    text = str(exc)
    return next((m for m in GPU_MODULES if f"No module named '{m}" in text), None)


def main(argv: list[str] | None = None) -> int:
    """Exit codes: 0 ran and met the target, 1 ran but missed it (bench MISS, golden targets), 2 error."""
    args = _parser().parse_args(argv)
    try:
        return _run(args)
    except Exception as exc:
        missing = _missing_gpu_module(exc)
        if missing:
            # The same ImportError comes from a broken shared library inside an installed package
            # (e.g. a missing libcublas), so show the original error too.
            print(f"gymvision {args.command}: {missing} is not installed here; {GPU_HINT}", file=sys.stderr)
            print(f"  original error: {type(exc).__name__}: {exc}", file=sys.stderr)
        else:
            print(f"gymvision {args.command}: error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2


def _count_live(seq: KeypointSequence, exercise, slug: str) -> int:
    from gymvision.live.counter import RepCounted, RepRejected, count_live

    full = partial = 0
    sets: set[int] = set()
    for e in count_live(seq, exercise):
        if isinstance(e, RepCounted):
            sets.add(e.set_index)
            full += not e.rep.partial
            partial += e.rep.partial
            flag = "  PARTIAL" if e.rep.partial else ""
            print(
                f"  set {e.set_index} rep {e.count}: {e.rep.t_start:6.2f}s -> {e.rep.t_end:6.2f}s  "
                f"extreme {e.rep.extreme:7.2f}  {e.side}{flag}"
            )
        elif isinstance(e, RepRejected):
            print(f"  rejected {e.t_start:6.2f}s -> {e.t:6.2f}s  {e.reason}")
        else:
            print(f"  set {e.set_index} ends at {e.t:6.2f}s ({e.reason}): {e.count} reps")
    print(f"{slug}: {full} reps ({partial} partial) in {len(sets)} set(s), live counter")
    return 0


def _run(args: argparse.Namespace) -> int:
    if args.command in calib_cli.COMMANDS:
        return calib_cli.run(args)
    if args.command in live_cli.COMMANDS:
        return live_cli.run(args)
    if args.command == "lab-report":
        return _lab_report(args)
    exercises = load_exercises()

    if args.command in ("count", "overlay") and args.exercise not in exercises:
        print(f"unknown exercise {args.exercise!r}; known: {', '.join(sorted(exercises))}", file=sys.stderr)
        return 2

    if args.command == "extract":
        from gymvision.extract import extract_keypoints
        from gymvision.pose import RtmlibEstimator

        args.output.parent.mkdir(parents=True, exist_ok=True)  # fail before minutes of pose, not after
        estimator = RtmlibEstimator(mode=args.mode, device=args.device, det_every=args.det_every)
        seq = extract_keypoints(args.video, estimator, args.rotate)
        seq.meta = {"mode": args.mode, "det_every": args.det_every}
        seq.save(args.output)
        detected = int((~np.isnan(seq.kps).all(axis=(1, 2))).sum())
        print(f"{args.output}: {len(seq)} frames, person found in {detected}")
        return 0

    if args.command == "count":
        seq = KeypointSequence.load(args.fixture)
        if args.live:
            return _count_live(seq, exercises[args.exercise], args.exercise)
        result = count_reps(seq, exercises[args.exercise])
        print(f"{args.exercise}: {result.count} reps ({result.partial_count} partial)")
        for r in result.reps:
            flag = "  PARTIAL" if r.partial else ""
            print(f"  rep {r.index}: {r.t_start:6.2f}s -> {r.t_end:6.2f}s  extreme {r.extreme:7.2f}{flag}")
        for r in result.rejected:
            print(f"  rejected {r.t_start:6.2f}s -> {r.t_end:6.2f}s  {r.reason}")
        return 0

    if args.command == "golden":
        results = evaluate(load_manifest(args.manifest), exercises)
        if not results:
            print(f"{args.manifest}: no sets in manifest; nothing to evaluate, targets MISSED")
            return 1
        for r in results:
            status = "PASS" if r.ok else "FAIL"
            if r.entry.reps_per_side is not None:
                exp, got = r.entry.reps_per_side, r.counted_per_side or {}
                expected = "/".join(f"{side[0].upper()}{n}" for side, n in exp.items())  # unchecked sides left out
                counts = f"expected {expected}  counted L{got.get('left', 0)}/R{got.get('right', 0)}  sets {r.sets}"
            else:
                counts = f"expected {r.entry.reps:3d}  counted {r.counted:3d}"
            print(f"{status}  {r.entry.fixture.name:32s} {r.entry.exercise:18s} {counts}  partial {r.partial}")
        dumbbell = [r for r in results if exercises[r.entry.exercise].category == "dumbbell"]
        ok = passes_targets(results, exercises)
        dumbbell_accuracy = f"{accuracy(dumbbell):.1%}" if dumbbell else "n/a"
        print(f"{len(results)} sets; dumbbell accuracy {dumbbell_accuracy}; targets {'MET' if ok else 'MISSED'}")
        return 0 if ok else 1

    if args.command == "overlay":
        from gymvision.overlay import render_overlay

        seq = KeypointSequence.load(args.fixture)
        result = count_reps(seq, exercises[args.exercise])
        n = render_overlay(args.video, seq, result, args.output, rotate=args.rotate)
        print(f"{args.output}: {n} frames, {result.count} reps")
        return 0

    if args.command == "bench":
        from gymvision.bench import (
            VRAM_BUDGET_MB,
            VRAM_POLL_SECONDS,
            VramMonitor,
            describe_input,
            format_providers,
            meets_target,
            run_benchmark,
            vram_report,
        )

        max_side = args.max_side or None
        print(describe_input(args.video, args.rotate, max_side, args.fps, args.mode, args.det_every))
        with VramMonitor(interval=VRAM_POLL_SECONDS) as vram:
            stats = run_benchmark(
                args.video,
                streams=args.streams,
                seconds=args.seconds,
                realtime=args.realtime,
                mode=args.mode,
                device=args.device,
                rotate=args.rotate,
                fps=args.fps,
                max_side=max_side,
                det_every=args.det_every,
            )
        all_ok = True
        for s in stats:
            ok = meets_target(s, args.fps)
            all_ok &= ok
            print(
                f"stream {s.stream}: {s.fps:5.1f} fps (target {args.fps:.1f})  p50 {s.p50_ms:5.1f} ms  "
                f"p95 {s.p95_ms:5.1f} ms  late {s.late_frames}/{s.frames}  {format_providers(s.providers)}  "
                f"{'OK' if ok else 'MISS'}"
            )
        if vram.before is not None:
            line, over = vram_report(vram.before, vram.peak, VRAM_BUDGET_MB)
            print(line)
            if over:
                print(f"warning: the bench used more than the {VRAM_BUDGET_MB} MiB VRAM budget", file=sys.stderr)
        return 0 if all_ok else 1

    if args.command == "models":
        from gymvision.models import prefetch_models

        for path in prefetch_models(args.mode):
            print(path)
        return 0

    return 2


if __name__ == "__main__":
    sys.exit(main())
