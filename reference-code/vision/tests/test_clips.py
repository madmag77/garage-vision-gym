import errno
import json
import logging
import shutil
import time

import numpy as np
import pytest

from gymvision.live.clips import (
    ClipEncoderThread,
    Clipper,
    H264Encoder,
    clip_event,
    pick_encoder,
    validate_clip_command,
)
from gymvision.live.frames import Frame
from gymvision.live.record import Recorder, iter_recording

from h264 import encode_h264, frame_packets

T0 = 1_800_000_000.0
FPS = 30


def _images(n: int) -> list[np.ndarray]:
    rng = np.random.default_rng(0)
    return [rng.integers(0, 255, (48, 64, 3), dtype=np.uint8) for _ in range(n)]


def _packets(seconds: float, gop: int = 15):
    """A camera's packets from T0, a keyframe every 0.5 s."""
    return frame_packets(encode_h264(_images(int(seconds * FPS)), fps=FPS, gop=gop), t0_ns=int(T0 * 1e9), fps=FPS)


def _t(packet) -> float:
    return packet.timestamp_ns / 1e9


def _clipper(tmp_path, done, **kwargs):
    return Clipper(tmp_path, "front", done.append, rotate=90, source="listen:5800", keep_s=4, hold_s=6, **kwargs)


def test_pick_encoder():
    assert pick_encoder("auto") in ("h264_nvenc", "libx264")
    assert pick_encoder("libx264") == "libx264"
    with pytest.raises(RuntimeError, match="no usable H.264 encoder"):
        pick_encoder("h264_nonexistent")


def test_the_encoder_keeps_frame_times_and_makes_a_keyframe_every_gop():
    enc = H264Encoder("libx264", fps=FPS, gop=30)
    out = []
    for i, image in enumerate(_images(60)):
        out += enc.encode(image, T0 + i / FPS)
    out += enc.flush()
    assert [t for _, _, t in out] == [T0 + i / FPS for i in range(60)]
    assert [i for i, (_, key, _) in enumerate(out) if key] == [0, 30]


def test_a_clip_runs_from_the_keyframe_before_t_from_to_t_to(tmp_path):
    done = []
    clipper = _clipper(tmp_path, done)
    packets = _packets(14)
    for p in packets[: 8 * FPS]:  # 8 s in: the ring holds 4..8 s
        clipper.feed(p)
    clipper.start("s1/set1", T0 + 5.2)
    for p in packets[8 * FPS : 12 * FPS]:
        clipper.feed(p)
    assert done == []  # written 6 s behind: up to T0 + 6 only
    clipper.stop("s1/set1", T0 + 9.0)
    (d,) = done
    assert (d.camera, d.clip, d.status, d.file) == ("front", "s1/set1", "saved", "s1/set1/front.h264")
    assert d.t_start == pytest.approx(T0 + 5.0) and d.t_end == pytest.approx(T0 + 9.0) and d.frames == 121
    frames = list(iter_recording(tmp_path / "s1" / "set1", "front"))
    assert len(frames) == 121 and frames[0].image.shape == (64, 48, 3)  # rotated 90 when read, like M2 recordings
    assert frames[-1].t == pytest.approx(T0 + 9.0)
    meta = json.loads((tmp_path / "s1" / "set1" / "front.meta.json").read_text())
    assert meta["kind"] == "packets" and meta["rotate"] == 90


def test_a_stop_before_the_post_roll_has_arrived_waits_for_it(tmp_path):
    done = []
    clipper = _clipper(tmp_path, done)
    packets = _packets(12)
    for p in packets[: 6 * FPS]:
        clipper.feed(p)
    clipper.start("s1/set1", T0 + 2.0)
    clipper.stop("s1/set1", T0 + 8.0)  # End set pressed right after the last rep
    for p in packets[6 * FPS : 8 * FPS]:
        clipper.feed(p)
    assert done == []
    clipper.feed(packets[8 * FPS])
    assert done[0].status == "saved" and done[0].t_end == pytest.approx(T0 + 8.0)


def test_discard_deletes_the_clip(tmp_path):
    done = []
    clipper = _clipper(tmp_path, done)
    packets = _packets(12)
    clipper.start("s1/set1", T0 + 0.5)
    for p in packets:
        clipper.feed(p)  # 6 s are on disk by now
    assert (tmp_path / "s1" / "set1" / "front.h264").exists()
    clipper.stop("s1/set1", T0 + 3.0, discard=True)
    assert done[0].status == "discarded" and done[0].file is None
    assert not (tmp_path / "s1").exists() and tmp_path.exists()


def test_a_clip_without_a_stop_is_cut_at_the_cap(tmp_path):
    done = []
    clipper = _clipper(tmp_path, done, max_clip_s=3)
    clipper.start("s1/set1", T0)
    for p in _packets(12):
        clipper.feed(p)
    assert done[0].status == "saved" and done[0].t_end == pytest.approx(T0 + 3.0)
    assert "capped" in done[0].message
    clipper.stop("s1/set1", T0 + 11.0)  # too late: ignored
    assert len(done) == 1


def test_a_clip_with_no_video_in_its_range_is_empty(tmp_path):
    done = []
    clipper = _clipper(tmp_path, done)
    for p in _packets(2):
        clipper.feed(p)
    clipper.start("s1/old", T0 - 100)
    clipper.stop("s1/old", T0 - 90)
    assert done[0].status == "empty" and done[0].file is None and not (tmp_path / "s1").exists()


def test_close_finishes_the_open_clip(tmp_path):
    done = []
    clipper = _clipper(tmp_path, done)
    packets = _packets(5)
    clipper.start("s1/set2", T0 + 1.0)
    for p in packets:
        clipper.feed(p)
    clipper.close()
    assert done[0].status == "saved" and done[0].t_end == pytest.approx(_t(packets[-1]))
    assert "camera stopped" in done[0].message


def test_frames_are_encoded_into_the_clipper_off_the_capture_thread(tmp_path):
    done = []
    clipper = Clipper(tmp_path, "side", done.append, keep_s=4, hold_s=6)
    encoder = ClipEncoderThread(H264Encoder("libx264", fps=FPS, gop=FPS), clipper, max_queue=200)
    encoder.start()
    clipper.start("s1/set1", T0)
    for i, image in enumerate(_images(90)):
        encoder.submit(Frame(T0 + i / FPS, image, i))
    encoder.stop()
    clipper.stop("s1/set1", T0 + 2.0)
    assert done[0].status == "saved" and done[0].frames == 61 and encoder.dropped == 0
    assert len(list(iter_recording(tmp_path / "s1" / "set1", "side"))) == 61


def test_clip_commands_and_events():
    validate_clip_command({"command": "record_start", "clip": "a1b2/c3-d4", "t_from": 1.5})
    validate_clip_command({"command": "record_stop", "clip": "a/b", "t_to": 2, "discard": False})
    for bad in [{"command": "record_start", "clip": "../x", "t_from": 1}, {"command": "record_start", "clip": "a",
                "t_from": 1}, {"command": "record_stop", "clip": "a/b"}, {"command": "record_stop", "clip": "a/b/c",
                "t_to": 1}, {"command": "record_start", "clip": "a/b", "t_from": "soon"}]:  # fmt: skip
        with pytest.raises(ValueError):
            validate_clip_command(bad)
    from gymvision.live.clips import ClipDone

    event = clip_event(ClipDone("side", "a/b", "saved", "a/b/side.h264", 1.0, 2.0, 31, ""), 5.0)
    assert event == {"type": "recording", "t": 5.0, "clip": "a/b", "camera": "side", "status": "saved",
                     "file": "a/b/side.h264", "t_start": 1.0, "t_end": 2.0, "frames": 31, "message": "",
                     "part": 1}  # fmt: skip


def test_stopping_an_encoder_that_failed_does_not_wait_for_its_full_queue(tmp_path):
    class Broken:
        def encode(self, image, t):
            raise RuntimeError("the encoder went away")

        def flush(self):
            return []

    encoder = ClipEncoderThread(Broken(), Clipper(tmp_path, "side", [].append), max_queue=2)
    encoder.start()
    for i, image in enumerate(_images(10)):
        encoder.submit(Frame(T0 + i / FPS, image, i))
    encoder.join(5.0)
    for i, image in enumerate(_images(3)):
        encoder.submit(Frame(T0 + i / FPS, image, i))  # the queue is full now: nobody takes from it
    started = time.monotonic()
    encoder.stop(timeout=3.0)
    assert time.monotonic() - started < 1.0 and isinstance(encoder.error, RuntimeError) and encoder.dropped > 0


def test_a_second_start_of_the_open_clip_changes_nothing(tmp_path, caplog):
    """Core re-sends record_start for a set it restored after a crash: the clip already recording keeps going."""
    done = []
    clipper = _clipper(tmp_path, done)
    packets = _packets(14)
    for p in packets[: 8 * FPS]:
        clipper.feed(p)
    clipper.start("s1/set1", T0 + 5.2)
    for p in packets[8 * FPS : 10 * FPS]:
        clipper.feed(p)
    with caplog.at_level(logging.DEBUG, logger="gymvision.live.clips"):
        clipper.start("s1/set1", T0 + 9.5)  # the re-sent start (core restarted)
    assert done == [] and any("s1/set1" in r.getMessage() for r in caplog.records if r.levelno == logging.DEBUG)
    for p in packets[10 * FPS : 12 * FPS]:
        clipper.feed(p)
    clipper.stop("s1/set1", T0 + 9.0)
    (d,) = done
    assert (d.clip, d.status, d.frames) == ("s1/set1", "saved", 121) and d.t_start == pytest.approx(T0 + 5.0)


def test_a_start_of_another_set_ends_the_open_clip_and_opens_a_new_one(tmp_path):
    done = []
    clipper = _clipper(tmp_path, done)
    packets = _packets(14)
    for p in packets[: 4 * FPS]:
        clipper.feed(p)
    clipper.start("s1/set1", T0 + 1.0)
    for p in packets[4 * FPS : 6 * FPS]:
        clipper.feed(p)
    clipper.start("s1/set2", T0 + 5.0)  # no stop came for set1: it ends where set2 starts
    assert [(d.clip, d.status) for d in done] == [("s1/set1", "saved")]
    assert done[0].t_end == pytest.approx(T0 + 5.0)
    for p in packets[6 * FPS :]:
        clipper.feed(p)
    clipper.stop("s1/set2", T0 + 7.0)
    assert [(d.clip, d.status) for d in done] == [("s1/set1", "saved"), ("s1/set2", "saved")]
    assert done[1].t_start == pytest.approx(T0 + 5.0) and done[1].t_end == pytest.approx(T0 + 7.0)


def test_a_clip_that_fails_to_write_is_reported_once(tmp_path, monkeypatch):
    """The packets after the one that failed are not written (each would report the error again)."""

    def unwritable(*args, **kwargs):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr("gymvision.live.clips.Recorder", unwritable)
    done = []
    clipper = _clipper(tmp_path, done)
    packets = _packets(14)
    for p in packets[: 8 * FPS]:
        clipper.feed(p)
    clipper.start("s1/set1", T0 + 1.0)  # 7 s of packets in the ring to write at once
    clipper.stop("s1/set1", T0 + 7.0)
    for p in packets[8 * FPS :]:
        clipper.feed(p)
    assert [(d.clip, d.status) for d in done] == [("s1/set1", "error")]
    assert "Permission denied" in done[0].message


def _disk_full(*args, **kwargs):
    raise OSError(errno.ENOSPC, "No space left on device")


def test_a_full_disk_when_the_clip_is_closed_is_reported_and_the_clipper_goes_on(tmp_path, monkeypatch):
    done = []
    clipper = _clipper(tmp_path, done)
    packets = _packets(14)
    for p in packets[: 8 * FPS]:
        clipper.feed(p)
    clipper.start("s1/set1", T0 + 5.0)
    with monkeypatch.context() as m:
        m.setattr(Recorder, "close", _disk_full)  # flushing the video or writing meta.json fails
        clipper.stop("s1/set1", T0 + 7.0)  # must not raise: it would end the camera process
    assert [(d.clip, d.status) for d in done] == [("s1/set1", "error")]
    assert "No space left" in done[0].message and done[0].file is None
    clipper.start("s1/set2", T0 + 9.0)  # the disk has room again: the next set's clip is saved
    for p in packets[8 * FPS :]:
        clipper.feed(p)
    clipper.stop("s1/set2", T0 + 11.0)
    assert [(d.clip, d.status) for d in done] == [("s1/set1", "error"), ("s1/set2", "saved")]


def test_a_full_disk_while_writing_is_reported_once_even_if_closing_fails_too(tmp_path, monkeypatch):
    done = []
    clipper = _clipper(tmp_path, done)
    packets = _packets(14)
    clipper.start("s1/set1", T0)
    for p in packets[: 7 * FPS]:
        clipper.feed(p)  # 1 s written
    monkeypatch.setattr(Recorder, "write_packet", _disk_full)
    monkeypatch.setattr(Recorder, "close", _disk_full)
    for p in packets[7 * FPS :]:
        clipper.feed(p)  # must not raise: it would end the encoder thread (or the Pi's packet thread)
    clipper.stop("s1/set1", T0 + 9.0)
    clipper.close()
    assert [(d.clip, d.status) for d in done] == [("s1/set1", "error")]
    assert "No space left" in done[0].message


def test_the_encoder_thread_survives_a_full_disk(tmp_path, monkeypatch):
    done = []
    clipper = Clipper(tmp_path, "side", done.append, keep_s=4, hold_s=6)
    encoder = ClipEncoderThread(H264Encoder("libx264", fps=FPS, gop=FPS), clipper, max_queue=200)
    encoder.start()
    monkeypatch.setattr(Recorder, "write_packet", _disk_full)
    monkeypatch.setattr(Recorder, "close", _disk_full)
    clipper.start("s1/set1", T0)
    for i, image in enumerate(_images(60)):
        encoder.submit(Frame(T0 + i / FPS, image, i))
    time.sleep(0.5)
    clipper.stop("s1/set1", T0 + 1.0)
    assert encoder.is_alive() and encoder.error is None
    encoder.stop()
    assert [(d.clip, d.status) for d in done] == [("s1/set1", "error")]


def test_record_start_is_refused_when_the_clips_disk_is_nearly_full(tmp_path, monkeypatch):
    done = []
    clipper = _clipper(tmp_path, done, min_free_bytes=2 * 10**9)
    free = {"bytes": 10**9}

    def usage(path):
        return shutil._ntuple_diskusage(10**12, 10**12 - free["bytes"], free["bytes"])

    monkeypatch.setattr("gymvision.live.clips.shutil.disk_usage", usage)
    packets = _packets(14)
    for p in packets[: 8 * FPS]:
        clipper.feed(p)
    clipper.start("s1/set1", T0 + 5.0)
    assert [(d.clip, d.status) for d in done] == [("s1/set1", "error")]
    assert "1.0 GB free" in done[0].message and "2.0 GB" in done[0].message
    clipper.stop("s1/set1", T0 + 7.0)
    assert len(done) == 1 and not (tmp_path / "s1").exists()
    free["bytes"] = 50 * 10**9
    clipper.start("s1/set2", T0 + 5.0)
    for p in packets[8 * FPS :]:
        clipper.feed(p)
    clipper.stop("s1/set2", T0 + 7.0)
    assert [(d.clip, d.status) for d in done][1:] == [("s1/set2", "saved")]


def test_a_clip_an_earlier_vision_process_saved_part_of_goes_on_in_a_new_part(tmp_path):
    """Vision restarted mid-set: the old process saved the set's clip so far when it stopped, and core sends the
    set's record_start again once the new one is up. The rest of the set is the clip's part 2, then 3, ..."""
    done = []
    packets = _packets(14)
    old = _clipper(tmp_path, done)
    old.start("s1/set1", T0)
    for p in packets[: 4 * FPS]:
        old.feed(p)
    old.close()  # the old process stops
    for n, (start, end) in enumerate([(4, 8), (8, 14)], 2):
        new = _clipper(tmp_path, done)  # a new process
        for p in packets[start * FPS : (start + 1) * FPS]:
            new.feed(p)
        new.start("s1/set1", T0)  # core's record_start again (t_from: 5 s before the set's first rep)
        for p in packets[(start + 1) * FPS : end * FPS]:
            new.feed(p)
        new.close()
        assert (done[-1].status, done[-1].part, done[-1].file) == ("saved", n, f"s1/set1/front-p{n}.h264")
        assert done[-1].t_start == pytest.approx(T0 + start)
    assert [(d.status, d.part, d.file) for d in done][0] == ("saved", 1, "s1/set1/front.h264")
    assert clip_event(done[1], 0.0)["part"] == 2
    frames = list(iter_recording(tmp_path / "s1" / "set1", "front-p2"))
    assert len(frames) == 4 * FPS and frames[0].t == pytest.approx(T0 + 4)
    meta = json.loads((tmp_path / "s1" / "set1" / "front-p2.meta.json").read_text())
    assert meta["camera"] == "front" and meta["file"] == "front-p2.h264"


def test_a_discard_deletes_every_part_of_the_clip(tmp_path):
    """Core deletes a discarded set (an all-partial one) with its recordings: the parts saved before are not kept."""
    done = []
    packets = _packets(14)
    old = _clipper(tmp_path, done)
    old.start("s1/set1", T0)
    for p in packets[: 4 * FPS]:
        old.feed(p)
    old.close()
    (tmp_path / "s1" / "set1" / "side.h264").write_bytes(b"")  # the other camera's: kept
    new = _clipper(tmp_path, done)
    new.start("s1/set1", T0)
    for p in packets[4 * FPS :]:
        new.feed(p)
    new.stop("s1/set1", T0 + 9.0, discard=True)
    assert (done[-1].status, done[-1].part) == ("discarded", 2)
    assert sorted(f.name for f in (tmp_path / "s1" / "set1").iterdir()) == ["side.h264"]


def test_an_empty_part_of_a_new_process_keeps_the_earlier_parts(tmp_path):
    """Vision restarted mid-set, core sent the set's record_start again, and the set ended (or vision stopped again)
    before a keyframe came: an empty clip. It deletes nothing (it wrote nothing), and its event names the part it
    would have been, not the earlier process's part 1, which core has stored."""
    done = []
    packets = _packets(14)
    old = _clipper(tmp_path, done)
    old.start("s1/set1", T0)
    for p in packets[: 4 * FPS]:
        old.feed(p)
    old.close()
    assert (done[-1].status, done[-1].part) == ("saved", 1)
    saved = sorted(f.name for f in (tmp_path / "s1" / "set1").iterdir())
    for finish in ("close", "stop"):
        new = _clipper(tmp_path, done)
        new.start("s1/set1", T0)
        if finish == "close":
            new.close()  # vision stops again
        else:
            new.feed(packets[4 * FPS + 1])  # no keyframe yet ...
            new.stop("s1/set1", T0 + 4.0)  # ... and the set has ended
        assert sorted(f.name for f in (tmp_path / "s1" / "set1").iterdir()) == saved
        assert (done[-1].status, done[-1].part, done[-1].file) == ("empty", 2, None)
