"""python3 -m gymcapture --server BOX_IP[:5800] [--source camera|file:PATH] [...]  (see pi/README.md)"""

from __future__ import annotations

import argparse
import signal
import sys
import threading
import time

from gymcapture.service import CaptureClient, parse_server
from gymcapture.sources import FileSource, PicameraSource


def _percentile(values: list[float], q: float) -> float:
    s = sorted(values)
    return s[min(len(s) - 1, max(0, round(q / 100 * (len(s) - 1))))]


def selftest_report(records: list[tuple[int, int, bool, int]]) -> dict:
    """records: (timestamp_ns, arrival_ns, keyframe, size) per encoded frame. ok: >= 25 fps, and stamps from
    0 to 150 ms before arrival (a stamp after its arrival means the clock mapping is wrong)."""
    stamps = [r[0] for r in records]
    span = (stamps[-1] - stamps[0]) / 1e9 if len(stamps) > 1 else 0.0
    fps = (len(stamps) - 1) / span if span > 0 else 0.0
    ages = [(arrival - stamp) / 1e6 for stamp, arrival, _, _ in records]
    keys = [i for i, r in enumerate(records) if r[2]]
    gaps = [b - a for a, b in zip(keys, keys[1:])]
    report = {
        "frames": len(records),
        "fps": fps,
        "age_p50_ms": _percentile(ages, 50) if ages else float("nan"),
        "age_p95_ms": _percentile(ages, 95) if ages else float("nan"),
        "age_min_ms": min(ages) if ages else float("nan"),
        "keyframe_every": _percentile(gaps, 50) if gaps else None,
        "kbit_s": sum(r[3] for r in records) * 8 / 1000 / span if span > 0 else 0.0,
    }
    report["ok"] = fps >= 25 and report["age_min_ms"] >= 0 and report["age_p95_ms"] <= 150
    return report


def selftest(source, seconds: float) -> int:
    records, lock = [], threading.Lock()

    def on_packet(payload: bytes, keyframe: bool, timestamp_ns: int) -> None:
        with lock:
            records.append((timestamp_ns, time.time_ns(), keyframe, len(payload)))

    hello = source.start(on_packet)
    time.sleep(seconds)
    source.stop()
    if not records:
        print("selftest: FAIL, no frames")
        return 1
    r = selftest_report(records)
    print(f"selftest: {hello}")
    print(
        f"selftest: {r['frames']} frames, {r['fps']:.1f} fps, keyframe every {r['keyframe_every']}, "
        f"{r['kbit_s']:.0f} kbit/s, stamp age p50 {r['age_p50_ms']:.1f} ms p95 {r['age_p95_ms']:.1f} ms "
        f"min {r['age_min_ms']:.1f} ms: {'PASS' if r['ok'] else 'FAIL'}"
    )
    return 0 if r["ok"] else 1


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="gymcapture", description="gym-app front-camera capture service")
    p.add_argument("--server", help="vision-live on the box: HOST[:PORT] (default port 5800)")
    p.add_argument("--source", default="camera", help="camera | file:PATH (a video played as the camera)")
    p.add_argument("--width", type=int, default=1920)
    p.add_argument("--height", type=int, default=1080)
    p.add_argument("--fps", type=int, default=30)
    p.add_argument("--bitrate", type=int, default=8_000_000)
    p.add_argument("--iperiod", type=int, default=15, help="an I-frame every N frames")
    p.add_argument("--exposure-us", type=int, default=4000, help="fixed exposure (4000 = 1/250 s)")
    p.add_argument("--gain", type=float, default=4.0, help="fixed analogue gain")
    p.add_argument("--lens-position", type=float, default=0.9, help="fixed focus in dioptres (1/m); -1: autofocus")
    p.add_argument("--stamp", choices=["sensor", "arrival"], default="sensor")
    p.add_argument("--queue", type=int, default=30, help="packets queued before dropping to the next keyframe")
    p.add_argument("--max-age-ms", type=float, default=500.0, help="drop packets older than this, to a keyframe")
    p.add_argument("--selftest", action="store_true", help="run the source for --seconds without a server; report")
    p.add_argument("--seconds", type=float, default=3.0)
    return p


def make_source(args: argparse.Namespace):
    if args.source == "camera":
        lens = None if args.lens_position < 0 else args.lens_position
        return PicameraSource(
            args.width, args.height, args.fps, args.bitrate, args.iperiod, args.exposure_us, args.gain, lens,
            args.stamp,
        )  # fmt: skip
    if args.source.startswith("file:"):  # --width/--height bound the size (the Pi's CPU can't x264 1080p30)
        size = max(args.width, args.height)
        return FileSource(args.source[5:], iperiod=args.iperiod, bitrate=args.bitrate, max_side=size)
    raise ValueError(f"unknown source {args.source!r}")


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    source = make_source(args)
    if args.selftest:
        return selftest(source, args.seconds)
    if not args.server:
        print("gymcapture: --server is required (or --selftest)", file=sys.stderr)
        return 2
    host, port = parse_server(args.server)
    client = CaptureClient(source, host, port, queue_packets=args.queue, max_age_s=args.max_age_ms / 1000)
    signal.signal(signal.SIGTERM, lambda *_: client.stop())
    signal.signal(signal.SIGINT, lambda *_: client.stop())
    client.run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
