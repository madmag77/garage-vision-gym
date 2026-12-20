import argparse
import itertools
import threading
import time

import cv2
import numpy as np
import pytest

from gymvision.live.frames import CaptureThread, Frame, LatestFrame
from gymvision.live.sources import (
    MjpegDecoder,
    ReplaySource,
    V4L2Source,
    capture_time,
    parse_controls,
    parse_size,
    v4l2_ctl_command,
)


def _frame(i, t=None):
    return Frame(float(i) if t is None else t, np.full((4, 6, 3), i, np.uint8), i)


def make_avi(path, n=10, size=(64, 48), fps=30.0):
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"MJPG"), fps, size)
    for i in range(n):
        writer.write(np.full((size[1], size[0], 3), 20 * i, np.uint8))
    writer.release()
    return path


class FakeClock:
    def __init__(self, t=1000.0):
        self.t = t

    def __call__(self):
        return self.t

    def sleep(self, seconds):
        self.t += max(0.0, seconds)


def test_latest_frame_wins_and_counts_the_dropped():
    box = LatestFrame()
    for i in range(3):
        box.put(_frame(i))
    assert box.get(timeout=0.1).seq == 2
    assert box.take_dropped() == 2 and box.take_dropped() == 0
    assert box.get(timeout=0.05) is None


def test_closing_wakes_a_waiting_reader_after_the_last_frame():
    box = LatestFrame()
    box.put(_frame(1))
    box.close()
    box.put(_frame(2))  # ignored after close
    assert box.get(timeout=0.1).seq == 1
    assert box.closed
    waiter = threading.Thread(target=lambda: box.get(timeout=5.0))
    waiter.start()
    waiter.join(timeout=1.0)
    assert not waiter.is_alive()


def test_capture_thread_feeds_the_mailbox_and_the_callback_then_closes():
    box, seen = LatestFrame(), []
    thread = CaptureThread([_frame(i) for i in range(5)], box, on_frame=seen.append)
    thread.start()
    thread.join(timeout=2.0)
    assert [f.seq for f in seen] == [0, 1, 2, 3, 4]
    assert box.get(timeout=0.1).seq == 4 and box.closed
    assert thread.error is None and thread.frames == 5


def test_capture_thread_keeps_the_source_error():
    def broken():
        yield _frame(0)
        raise OSError("camera unplugged")

    thread = CaptureThread(broken(), LatestFrame())
    thread.start()
    thread.join(timeout=2.0)
    assert isinstance(thread.error, OSError)


def test_replay_plays_at_real_time_pace_stamped_with_the_due_time(tmp_path):
    clock = FakeClock()
    frames = list(ReplaySource(make_avi(tmp_path / "a.avi"), clock=clock, sleep=clock.sleep))
    assert [f.seq for f in frames] == list(range(10))
    np.testing.assert_allclose([f.t for f in frames], 1000.0 + np.arange(10) / 30.0)
    assert clock.t == pytest.approx(1000.0 + 9 / 30.0)
    assert frames[3].image.mean() == pytest.approx(60, abs=3)


def test_replay_uses_recorded_timestamps_and_loops(tmp_path):
    clock = FakeClock()
    stamps = [50.0 + 0.04 * i for i in range(10)]  # a 25 fps recording
    src = ReplaySource(make_avi(tmp_path / "a.avi"), timestamps=stamps, loop=True, clock=clock, sleep=clock.sleep)
    frames = list(itertools.islice(src, 15))
    np.testing.assert_allclose([f.t for f in frames[:10]], 1000.0 + 0.04 * np.arange(10))
    assert frames[10].t > frames[9].t and frames[10].seq == 10


def test_replay_rotates_and_downscales(tmp_path):
    clock = FakeClock()
    avi = make_avi(tmp_path / "a.avi", size=(64, 48))
    src = ReplaySource(avi, rotate=90, max_side=32, clock=clock, sleep=clock.sleep)
    assert next(iter(src)).image.shape == (32, 24, 3)


def test_first_image_closes_its_decoder(tmp_path, monkeypatch):
    """The decoder holds the file (cv2.VideoCapture, an av container) until it is closed; first_image must close it
    itself, not leave it to the garbage collector."""
    import gymvision.live.sources as sources

    opened, closed = [], []

    def decode_file(path, rotate=0, max_side=None):
        try:
            for i in range(3):
                yield i / 30, np.full((4, 4, 3), i, np.uint8)
        finally:
            closed.append(path)

    def tracked(*args, **kwargs):
        gen = decode_file(*args, **kwargs)
        opened.append(gen)  # held here, so only an explicit close() ends it
        return gen

    monkeypatch.setattr(sources, "decode_file", tracked)
    image = ReplaySource(tmp_path / "x.avi").first_image()
    assert image is not None and image[0, 0, 0] == 0
    assert len(opened) == 1 and closed == [tmp_path / "x.avi"]
    video = make_avi(tmp_path / "in.avi", n=3)
    monkeypatch.undo()
    assert ReplaySource(video).first_image().shape == (48, 64, 3)


@pytest.mark.parametrize(
    ("buffer_ms", "expected"),
    [(49_980.0, 999.98), (0.0, 1000.0), (float("nan"), 1000.0), (40_000.0, 1000.0), (50_100.0, 1000.0)],
)
def test_capture_time_maps_the_driver_timestamp_or_falls_back(buffer_ms, expected):
    assert capture_time(buffer_ms, now_real=1000.0, now_mono=50.0) == pytest.approx(expected)


def test_v4l2_controls():
    assert parse_controls("") == {}
    controls = parse_controls("auto_exposure=1, exposure_time_absolute=40")
    assert controls == {"auto_exposure": "1", "exposure_time_absolute": "40"}
    assert v4l2_ctl_command("/dev/video0", controls) == [
        "v4l2-ctl", "-d", "/dev/video0", "--set-ctrl", "auto_exposure=1,exposure_time_absolute=40",
    ]  # fmt: skip


def jpeg(width, height, value=0):
    """Raw MJPEG bytes as the camera hands them over in raw mode: a (1, N) uint8 array."""
    ok, buf = cv2.imencode(".jpg", np.full((height, width, 3), value, np.uint8))
    return buf.reshape(1, -1)


class FakeCapture:
    """A webcam in OpenCV's raw mode (CONVERT_RGB 0). gives: the (width, height, fourcc) it negotiates whatever is
    asked (default: what is asked). bad: the frame numbers whose buffer is not a JPEG; empty: those whose buffer is
    empty."""

    def __init__(self, n, fail_at=None, gives=None, bad=(), empty=()):
        self.n, self.fail_at, self.gives, self.bad, self.empty, self.i = n, fail_at, gives, set(bad), set(empty), 0
        self.props, self.released = {}, False

    def isOpened(self):
        return True

    def set(self, prop, value):
        self.props[prop] = value
        return True

    def _format(self):
        if self.gives is not None:
            return self.gives
        p = self.props
        return p.get(cv2.CAP_PROP_FRAME_WIDTH), p.get(cv2.CAP_PROP_FRAME_HEIGHT), p.get(cv2.CAP_PROP_FOURCC)

    def grab(self):
        if self.i >= self.n or self.i == self.fail_at:
            return False
        self.i += 1
        return True

    def get(self, prop):
        width, height, fourcc = self._format()
        if prop == cv2.CAP_PROP_FRAME_WIDTH:
            return float(width)
        if prop == cv2.CAP_PROP_FRAME_HEIGHT:
            return float(height)
        if prop == cv2.CAP_PROP_FOURCC:
            return float(fourcc)
        assert prop == cv2.CAP_PROP_POS_MSEC
        return 49_980.0  # the driver's buffer time, 20 ms before the grab (monotonic 50.0)

    def retrieve(self):
        assert self.props.get(cv2.CAP_PROP_CONVERT_RGB) == 0, "decoded by OpenCV (libjpeg prints per frame)"
        if self.i in self.bad:
            return True, np.frombuffer(b"not a jpeg", np.uint8).reshape(1, -1)
        if self.i in self.empty:
            return True, np.zeros((1, 0), np.uint8)
        width, height, _ = self._format()
        return True, jpeg(int(width), int(height), 10 * self.i)

    def release(self):
        self.released = True


def _source(caps, **kw):
    """A V4L2Source on fake captures (a list: one per open), 64x48 unless told otherwise."""
    kw = {"width": 64, "height": 48, "sleep": lambda s: None, **kw}
    return V4L2Source("/dev/video0", capture_factory=lambda device: caps.pop(0), **kw)


def test_v4l2_source_sets_mjpeg_rotates_stamps_and_reopens():
    caps = [FakeCapture(10, fail_at=2), FakeCapture(10)]
    calls = []
    src = _source(
        caps, rotate=90, controls={"focus_automatic_continuous": "0"},
        run=lambda cmd, **kw: calls.append(cmd) or type("R", (), {"returncode": 0, "stderr": ""})(),
        clock=lambda: 1000.0, monotonic=lambda: 50.0,
    )  # fmt: skip
    frames = list(itertools.islice(src, 4))
    src.close()
    assert [f.seq for f in frames] == [0, 1, 2, 3]
    assert frames[0].image.shape == (64, 48, 3)
    assert frames[0].t == pytest.approx(999.98)
    assert src.reopens == 1
    assert calls[0] == ["v4l2-ctl", "-d", "/dev/video0", "--set-ctrl", "focus_automatic_continuous=0"]


def test_v4l2_source_requests_mjpeg_1080p30_raw():
    cap = FakeCapture(1)
    src = V4L2Source("/dev/video0", capture_factory=lambda d: cap, sleep=lambda s: None)
    frame = next(iter(src))
    src.close()
    assert cap.props[cv2.CAP_PROP_FOURCC] == cv2.VideoWriter_fourcc(*"MJPG")
    assert (cap.props[cv2.CAP_PROP_FRAME_WIDTH], cap.props[cv2.CAP_PROP_FRAME_HEIGHT]) == (1920, 1080)
    assert cap.props[cv2.CAP_PROP_FPS] == 30
    assert cap.props[cv2.CAP_PROP_BUFFERSIZE] == 2  # with 1 the camera skips every other frame while we hold one
    assert cap.props[cv2.CAP_PROP_CONVERT_RGB] == 0  # the MJPEG buffer as it came: PyAV decodes it
    assert frame.image.shape == (1920, 1080, 3)  # rotated upright (90)


def test_v4l2_source_requests_the_given_size():
    cap = FakeCapture(1)
    src = _source([cap], width=1280, height=720, rotate=0)
    frame = next(iter(src))
    src.close()
    assert (cap.props[cv2.CAP_PROP_FRAME_WIDTH], cap.props[cv2.CAP_PROP_FRAME_HEIGHT]) == (1280, 720)
    assert frame.image.shape == (720, 1280, 3)


@pytest.mark.parametrize(
    ("gives", "named"),
    [((1280, 960, cv2.VideoWriter_fourcc(*"MJPG")), "MJPG 1280x960"),
     ((1920, 1080, cv2.VideoWriter_fourcc(*"YUYV")), "YUYV 1920x1080")],
)  # fmt: skip
def test_v4l2_source_refuses_a_format_the_camera_does_not_give(gives, named):
    caps = [FakeCapture(10, gives=gives) for _ in range(2)]
    tried = list(caps)
    src = _source(caps, width=1920, height=1080, sleep=lambda s: src.close())  # one try
    assert list(src) == []
    assert "MJPG 1920x1080" in src.last_error and named in src.last_error
    assert "v4l2-ctl -d /dev/video0 --list-formats-ext" in src.last_error
    assert tried[0].released and tried[0].i == 0  # released at once, no frame read


def test_v4l2_source_decodes_the_raw_mjpeg():
    src = _source([FakeCapture(3)], rotate=0)
    frames = list(itertools.islice(src, 3))
    src.close()
    assert [f.image.shape for f in frames] == [(48, 64, 3)] * 3
    assert [int(np.median(f.image)) for f in frames] == [10, 20, 30]


def test_a_frame_that_fails_to_decode_is_skipped_and_counted():
    src = _source([FakeCapture(5, bad={2})], rotate=0)
    frames = list(itertools.islice(src, 4))
    src.close()
    assert [f.seq for f in frames] == [0, 1, 2, 3]
    assert [int(np.median(f.image)) for f in frames] == [10, 30, 40, 50]  # frame 2 is gone
    assert src.decode_errors == 1 and src.reopens == 0
    assert src.stats()["decode_errors"] == 1


def test_an_empty_buffer_is_skipped_and_later_frames_still_decode():
    """An empty packet would put FFmpeg's decoder at end of stream: every later frame would fail until a reopen."""
    src = _source([FakeCapture(6, empty={2})], rotate=0)
    frames = list(itertools.islice(src, 5))
    src.close()
    assert [int(np.median(f.image)) for f in frames] == [10, 30, 40, 50, 60]
    assert src.decode_errors == 1 and src.reopens == 0


def test_the_error_is_cleared_by_the_first_good_frame_after_a_reopen():
    src = _source([FakeCapture(10, fail_at=2), FakeCapture(10)], rotate=0)
    errors = [src.last_error for _ in itertools.islice(src, 3)]
    src.close()
    assert errors == [None, None, None] and src.reopens == 1  # "grab failed" is gone once frames come again
    refused = FakeCapture(10, gives=(1280, 960, cv2.VideoWriter_fourcc(*"MJPG")))
    src = _source([refused, FakeCapture(10)], width=1920, height=1080, rotate=0)
    it = iter(src)
    next(it)
    assert src.last_error is None and src.reopens == 0  # the refusal before the first open is cleared too
    src.close()


def _ran(calls):
    return lambda cmd, **kw: calls.append(cmd) or type("R", (), {"returncode": 0, "stderr": ""})()


def test_mode_controls_are_applied_before_the_controls_they_unlock():
    """The C310 drops an exposure_time_absolute set in the same call that turns auto exposure off."""
    controls = {"auto_exposure": "1", "exposure_dynamic_framerate": "0", "exposure_time_absolute": "100",
                "white_balance_automatic": "0", "gain": "255"}  # fmt: skip
    calls = []
    src = _source([FakeCapture(2)], controls=controls, run=_ran(calls))
    next(iter(src))
    src.close()
    assert calls == [
        v4l2_ctl_command("/dev/video0", {"auto_exposure": "1", "white_balance_automatic": "0"}),
        v4l2_ctl_command("/dev/video0", controls),
    ]


@pytest.mark.parametrize(
    "controls",
    [{"exposure_time_absolute": "100", "gain": "255"}, {"auto_exposure": "1", "focus_automatic_continuous": "0"}],
)
def test_controls_are_one_call_without_mode_controls_or_with_only_those(controls):
    calls = []
    src = _source([FakeCapture(2)], controls=controls, run=_ran(calls))
    next(iter(src))
    src.close()
    assert calls == [v4l2_ctl_command("/dev/video0", controls)]


def test_a_failing_v4l2_ctl_releases_the_capture():
    cap = FakeCapture(10)

    def no_v4l2_ctl(cmd, **kw):
        raise FileNotFoundError("v4l2-ctl")

    src = _source([cap], controls={"auto_exposure": "1"}, run=no_v4l2_ctl, sleep=lambda s: src.close())
    assert list(src) == []
    assert cap.released and "v4l2-ctl" in src.last_error


def test_a_failing_decoder_factory_releases_the_capture():
    cap = FakeCapture(10)

    def broken():
        raise RuntimeError("no PyAV")

    src = _source([cap], decoder_factory=broken)
    with pytest.raises(RuntimeError):
        next(iter(src))
    assert cap.released


def test_a_second_of_failed_decodes_reopens_the_camera():
    caps = [FakeCapture(100, bad=range(100)), FakeCapture(10)]
    errors = []  # last_error while waiting to reopen
    src = _source(caps, fps=5, rotate=0, sleep=lambda s: errors.append(src.last_error))
    frame = next(iter(src))
    src.close()
    assert src.reopens == 1 and src.decode_errors == 5  # fps frames in a row
    assert len(errors) == 1 and "5 frames in a row failed to decode" in errors[0]
    assert int(np.median(frame.image)) == 10  # the reopened camera's first frame


def test_the_decoder_can_be_injected():
    seen = []

    def decode(data):
        seen.append(data)
        return np.zeros((48, 64, 3), np.uint8)

    src = _source([FakeCapture(2)], rotate=0, decoder_factory=lambda: decode)
    next(iter(src))
    src.close()
    assert seen and seen[0][:2] == b"\xff\xd8"  # the JPEG bytes as the camera sent them


def test_mjpeg_decoding_is_silent_on_the_webcams_corrupt_jpeg_data(capfd):
    """The C310's JPEGs carry extraneous bytes before a marker: libjpeg (OpenCV) prints a line to stderr per frame."""
    data = jpeg(64, 48, 100).tobytes()
    i = data.find(b"\xff\xda")
    corrupt = data[:i] + b"\x00\x00\x00" + data[i:]
    decode = MjpegDecoder()
    capfd.readouterr()
    images = [decode(corrupt) for _ in range(3)]
    assert images[0].shape == (48, 64, 3) and int(np.median(images[0])) == 100
    assert capfd.readouterr() == ("", "")
    with pytest.raises(ValueError):
        decode(b"not a jpeg")
    assert capfd.readouterr() == ("", "")


def test_parse_size():
    assert parse_size("1280x720") == (1280, 720)
    assert parse_size("1920X1080") == (1920, 1080)
    for bad in ("1280", "0x720", "-1x720", "axb", "1280x", "1280x720x3", ""):
        with pytest.raises(argparse.ArgumentTypeError):
            parse_size(bad)


def test_replay_close_stops_iteration(tmp_path):
    src = ReplaySource(make_avi(tmp_path / "a.avi"), loop=True)
    it = iter(src)
    next(it)
    src.close()
    t0 = time.monotonic()
    assert list(it) == [] and time.monotonic() - t0 < 1.0
