import sys
import threading

import av
import numpy as np

import gymcapture.sources as sources
from gymcapture.__main__ import selftest_report


def _video(path, n=12, size=(64, 48)):
    with av.open(str(path), "w") as container:
        stream = container.add_stream("mpeg4", rate=30)
        stream.width, stream.height, stream.pix_fmt = size[0], size[1], "yuv420p"
        for i in range(n):
            frame = av.VideoFrame.from_ndarray(np.full((size[1], size[0], 3), 10 * i, np.uint8), format="rgb24")
            for packet in stream.encode(frame):
                container.mux(packet)
        for packet in stream.encode():
            container.mux(packet)
    return path


def test_file_source_streams_h264_at_the_files_pace(tmp_path):
    got, done = [], threading.Event()

    def on_packet(payload, keyframe, timestamp_ns):
        got.append((payload, keyframe, timestamp_ns))
        if len(got) == 12:
            done.set()

    src = sources.FileSource(_video(tmp_path / "a.mp4"), iperiod=5, loop=False)
    hello = src.start(on_packet)
    assert done.wait(5.0)
    src.stop()
    assert (hello["width"], hello["height"], hello["codec"]) == (64, 48, "h264")
    assert [i for i, (_, key, _) in enumerate(got) if key] == [0, 5, 10]
    steps = np.diff([t for _, _, t in got]) / 1e6
    np.testing.assert_allclose(steps, 1000 / 30, atol=0.01)
    assert got[0][0].startswith(b"\x00\x00\x00\x01")  # Annex B, with SPS/PPS on the keyframe


def test_file_source_skips_frames_it_is_late_for_instead_of_falling_behind(tmp_path):
    """Like a camera, the file source keeps to real time: when encoding is slower than the file's frame rate (the
    Pi's CPU at times, Task 32), frames already more than a frame late are skipped. Before, it encoded every frame,
    fell behind for good, and the client dropped every packet as too old: the link went silent."""
    now = [0]  # a fake clock (ns) that only moves while a packet is handled: each costs 60 ms, 30 fps allows 33
    got = []

    def on_packet(payload, keyframe, timestamp_ns):
        got.append((now[0], timestamp_ns))
        now[0] += 60_000_000

    src = sources.FileSource(_video(tmp_path / "a.mp4", n=12), iperiod=5, loop=False, clock_ns=lambda: now[0])
    src.start(on_packet)
    src._thread.join(5.0)  # the whole file (loop=False): stopping after the 6th packet raced the 4th skip
    assert not src._thread.is_alive() and len(got) >= 6
    lags_ms = [(sent - stamp) / 1e6 for sent, stamp in got]
    assert max(lags_ms) < 2 * 1000 / 30  # bounded; without skipping it grows by 27 ms a frame
    assert src.skipped >= 4  # every other frame from the third on


def test_file_source_never_goes_quiet_when_even_decoding_is_too_slow(tmp_path):
    """A throttled Pi (under-voltage: 600 MHz) decodes slower than real time, so skipping alone never catches up and
    nothing would be sent: the box drops a link silent for 2 s. At most max_gap_s between frames; a frame sent
    after a gap is stamped when it is sent (the schedule starts again from there)."""
    now = [0]

    def clock():  # each reading 100 ms after the last: decoding a frame takes 3x its 33 ms
        now[0] += 100_000_000
        return now[0] - 100_000_000

    got = []
    src = sources.FileSource(_video(tmp_path / "a.mp4", n=24), iperiod=5, loop=False, max_gap_s=0.2, clock_ns=clock)
    src.start(lambda payload, keyframe, timestamp_ns: got.append((now[0], timestamp_ns)))
    src._thread.join(5.0)
    assert len(got) >= 8
    sent = [t for t, _ in got]
    assert max(b - a for a, b in zip(sent, sent[1:])) <= 0.2e9 + 0.1e9  # max_gap_s, plus one clock reading
    assert max(t - stamp for t, stamp in got) <= 0.1e9  # never behind by more than a reading


def test_picamera2_is_only_imported_when_the_camera_starts():
    assert "picamera2" not in sys.modules
    sources.PicameraSource()  # constructing is fine on any machine
    assert "picamera2" not in sys.modules


def test_selftest_report():
    stamps = [1_000_000_000 + round(i * 1e9 / 30) for i in range(90)]
    records = [(t, t + 40_000_000, i % 15 == 0, 30_000) for i, t in enumerate(stamps)]
    report = selftest_report(records)
    assert round(report["fps"]) == 30 and report["age_p95_ms"] == 40.0 and report["keyframe_every"] == 15
    assert report["ok"]
    late_clock = [(t, t - 5_000_000, k, s) for t, _, k, s in records]  # stamped 5 ms in the future: wrong clock
    assert not selftest_report(late_clock)["ok"]
