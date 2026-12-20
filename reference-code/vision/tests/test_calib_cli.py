import json

import cv2
import numpy as np
import pytest

from gymvision.calib import cli as calib_cli
from gymvision.calib.board import BoardSpec
from gymvision.calib.extrinsics import Extrinsics
from gymvision.calib.intrinsics import Intrinsics
from gymvision.calib.store import activate, build_calibration, load_active
from gymvision.cli import main
from gymvision.fusion.synthetic import front_camera, side_camera
from gymvision.live.frames import Frame
from gymvision.live.record import Recorder

from synthetic_calib import board_views, stereo_views

SIDE, FRONT = side_camera(), front_camera()
BLANK = np.zeros((1920, 1080, 3), np.uint8)


def _record(directory, camera, n, image=BLANK, t0=100.0):
    with Recorder(directory, camera) as rec:
        for i in range(n):
            rec.write_frame(Frame(t0 + i / 30, image, i))


def _fake_detector(monkeypatch, detections):
    """detect_charuco returns these in call order (extrinsics calls it side, front, side, front, ...)."""
    it = iter(detections)
    monkeypatch.setattr(calib_cli, "detect_charuco", lambda image, spec: next(it, None))


def _intr(cam, model):
    return Intrinsics(cam.name, cam.K, cam.dist, cam.size, 0.2, 24, 0.9, model)


def _scene(seed=0):
    rng = np.random.default_rng(seed)
    return cv2.GaussianBlur(rng.integers(0, 255, (1920, 1080, 3), dtype=np.uint8), (7, 7), 0)


def test_intrinsics_command(tmp_path, monkeypatch, capsys):
    views = board_views(SIDE)
    _record(tmp_path / "rec", "side", len(views))
    _fake_detector(monkeypatch, views)
    out = tmp_path / "side.json"
    argv = ["calibrate", "intrinsics", str(tmp_path / "rec"), "--camera", "side", "--every", "1", "-o", str(out)]
    assert main(argv) == 0
    intr = Intrinsics.load(out)
    assert intr.camera == "side" and intr.size == (1080, 1920) and intr.model == "standard"
    assert "PASS" in capsys.readouterr().out


def test_intrinsics_command_fails_the_gate_on_few_views(tmp_path, monkeypatch, capsys):
    views = board_views(SIDE)[:6]
    _record(tmp_path / "rec", "side", len(views))
    _fake_detector(monkeypatch, views)
    argv = ["calibrate", "intrinsics", str(tmp_path / "rec"), "--camera", "side", "--every", "1",
            "-o", str(tmp_path / "s.json")]  # fmt: skip
    assert main(argv) == 1
    assert "FAIL" in capsys.readouterr().out and (tmp_path / "s.json").exists()


def test_extrinsics_command_writes_activates_and_keeps_reference_frames(tmp_path, monkeypatch):
    pairs = stereo_views(SIDE, FRONT, n=20)
    rec = tmp_path / "rec"
    _record(rec, "side", len(pairs), _scene(1))
    _record(rec, "front", len(pairs), _scene(2))
    _fake_detector(monkeypatch, [d for pair in pairs for d in pair])
    _intr(SIDE, "standard").save(tmp_path / "side.json")
    _intr(FRONT, "rational").save(tmp_path / "front.json")
    calib = tmp_path / "calib"
    argv = [
        "calibrate", "extrinsics", str(rec), "--side-intrinsics", str(tmp_path / "side.json"),
        "--front-intrinsics", str(tmp_path / "front.json"), "--every", "1", "--calib-dir", str(calib), "--activate",
    ]  # fmt: skip
    assert main(argv) == 0
    cal = load_active(calib)
    assert cal is not None and cal.passed and cal.pairs == len(pairs)
    assert set(cal.reference_images) == {"side", "front"}
    assert all((calib / name).exists() for name in cal.reference_images.values())


def _active_calibration(calib, references=None):
    R = FRONT.R @ SIDE.R.T
    cal = build_calibration(
        _intr(SIDE, "standard"), _intr(FRONT, "rational"), Extrinsics(R, FRONT.t - R @ SIDE.t, 0.4, 15), BoardSpec(),
        reference_images=references,
    )  # fmt: skip
    activate(calib, cal.save(calib))
    return cal


def test_timesync_command_stores_the_offset_as_a_new_version(tmp_path, monkeypatch, capsys):
    calib = tmp_path / "calib"
    before = _active_calibration(calib)
    t = np.arange(0.0, 20.0, 1 / 30)
    wave = lambda x: np.sin(2 * np.pi * 0.7 * x) + 0.5 * np.sin(2 * np.pi * 1.9 * x + 1.0)  # noqa: E731
    tracks = {"side": (t, wave(t)), "front": (t - 0.023, 2.0 * wave(t))}
    monkeypatch.setattr(calib_cli, "_joint_track", lambda rec, camera, args: tracks[camera])
    monkeypatch.setattr(calib_cli, "prefetch_models", lambda mode: None)
    _record(tmp_path / "rec", "side", 1)
    argv = ["calibrate", "timesync", str(tmp_path / "rec"), "--calib-dir", str(calib), "--activate"]
    assert main(argv) == 0
    after = load_active(calib)
    assert after.id != before.id
    assert after.time_offset_s["front"] == pytest.approx(0.023, abs=0.002)
    assert "the front camera's clock is" in capsys.readouterr().out


@pytest.mark.parametrize(("front_early_s", "words"), [(0.023, "23.0 ms behind"), (-0.031, "31.0 ms ahead of")])
def test_timesync_says_which_camera_is_behind(tmp_path, monkeypatch, capsys, front_early_s, words):
    calib = tmp_path / "calib"
    _active_calibration(calib)
    t = np.arange(0.0, 20.0, 1 / 30)
    wave = lambda x: np.sin(2 * np.pi * 0.7 * x) + 0.5 * np.sin(2 * np.pi * 1.9 * x + 1.0)  # noqa: E731
    tracks = {"side": (t, wave(t)), "front": (t - front_early_s, 2.0 * wave(t))}
    monkeypatch.setattr(calib_cli, "_joint_track", lambda rec, camera, args: tracks[camera])
    monkeypatch.setattr(calib_cli, "prefetch_models", lambda mode: None)
    assert main(["calibrate", "timesync", str(tmp_path / "rec"), "--calib-dir", str(calib)]) == 0
    out = capsys.readouterr().out
    assert f"the front camera's clock is {words} the side camera's" in out


def test_grabbing_a_frame_gives_up_after_a_timeout():
    import time

    from h264 import free_port

    start = time.monotonic()
    with pytest.raises(ValueError, match="no frame"):
        calib_cli._grab(f"listen:127.0.0.1:{free_port()}", 90, warmup=1, timeout=0.5)  # no Pi connects
    assert time.monotonic() - start < 3.0


@pytest.mark.parametrize(("shift", "code"), [(0, 0), (12, 1)])
def test_check_command_compares_with_the_reference_frames(tmp_path, shift, code, capsys):
    calib = tmp_path / "calib"
    calib.mkdir()
    scenes = {"side": _scene(1), "front": _scene(2)}
    for camera, image in scenes.items():
        cv2.imwrite(str(calib / f"ref.{camera}.jpg"), image)
    _active_calibration(calib, {c: f"ref.{c}.jpg" for c in scenes})
    rec = tmp_path / "rec"
    for camera, image in scenes.items():
        moved = np.roll(image, shift, axis=1) if camera == "front" else image
        _record(rec, camera, 3, moved)
    argv = [
        "calibrate", "check", "--side", f"rec:{rec}:side", "--front", f"rec:{rec}:front",
        "--warmup-frames", "1", "--calib-dir", str(calib),
    ]  # fmt: skip
    assert main(argv) == code
    out = capsys.readouterr().out
    assert ("MOVED" in out) == bool(code)


def test_show_command(tmp_path, capsys):
    calib = tmp_path / "calib"
    cal = _active_calibration(calib)
    assert main(["calibrate", "show", "--calib-dir", str(calib)]) == 0
    out = capsys.readouterr().out
    assert cal.id in out and "front camera at" in out
    assert main(["calibrate", "show", "--calib-dir", str(tmp_path / "none")]) == 1
    json.loads((calib / f"calibration-{cal.id}.json").read_text())


def test_check_opens_each_camera_at_its_size(tmp_path, monkeypatch):
    calib = tmp_path / "calib"
    calib.mkdir()
    for camera in ("side", "front"):
        cv2.imwrite(str(calib / f"ref.{camera}.jpg"), _scene(1))
    _active_calibration(calib, {c: f"ref.{c}.jpg" for c in ("side", "front")})
    grabs = []

    def grab(spec, rotate, warmup, timeout=20.0, size=None):
        grabs.append((spec, size))
        return _scene(1)

    monkeypatch.setattr(calib_cli, "_grab", grab)
    argv = ["calibrate", "check", "--side", "v4l2:/dev/video0", "--front", "v4l2:/dev/video2"]
    argv += ["--calib-dir", str(calib)]
    assert main([*argv, "--side-size", "1280x720", "--front-size", "1920x1200"]) == 0
    assert main(argv) == 0
    assert grabs == [("v4l2:/dev/video0", (1280, 720)), ("v4l2:/dev/video2", (1920, 1200)),
                     ("v4l2:/dev/video0", (1920, 1080)), ("v4l2:/dev/video2", (1920, 1080))]  # fmt: skip


def test_grab_opens_the_source_at_the_given_size(monkeypatch):
    from gymvision.live import sources

    seen = []

    class OneFrame:
        def __iter__(self):
            yield Frame(1.0, BLANK, 0)

        def close(self):
            pass

    monkeypatch.setattr(sources, "open_source", lambda spec, rotate, **kw: seen.append(kw.get("size")) or OneFrame())
    calib_cli._grab("v4l2:/dev/video0", 90, warmup=0, size=(1280, 720))
    assert seen == [(1280, 720)]
