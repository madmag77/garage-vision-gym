import itertools
import socket
import threading
import time

import pytest

from gymvision.live.front import ClockOffsetEstimator, FrontReceiver
from gymvision.live.sources import ReplaySource, V4L2Source, open_source

from h264 import T0_NS, FakePi, encode_h264, frame_packets, free_port, gray_images


def _take(receiver, n, timeout=10.0):
    watchdog = threading.Timer(timeout, receiver.close)
    watchdog.start()
    try:
        return list(itertools.islice(receiver, n))
    finally:
        watchdog.cancel()
        receiver.close()


def _pair(sessions, interval=0.0, skew_ns=0, **kwargs):
    """A receiver on a free port and a fake Pi that connects to it."""
    port = free_port()
    receiver = FrontReceiver("127.0.0.1", port, rotate=0, **kwargs)
    return receiver, FakePi(port, sessions, interval=interval, skew_ns=skew_ns)


def test_frames_arrive_decoded_in_order_with_the_pi_timestamps():
    receiver, _ = _pair([frame_packets(encode_h264(gray_images(30)))])
    frames = _take(receiver, 25)
    assert [f.seq for f in frames] == list(range(25))
    assert frames[10].t == pytest.approx((T0_NS + round(10 * 1e9 / 30)) / 1e9)
    assert frames[10].image.shape == (48, 64, 3)
    assert frames[10].image.mean() == pytest.approx(20 + 70, abs=4)
    assert receiver.hello["camera"] == "front" and receiver.stats()["peer"] == "127.0.0.1"
    assert receiver.stats()["decode_lag"] <= 1


def test_a_gap_in_the_sequence_waits_for_the_next_keyframe():
    receiver, _ = _pair([frame_packets(encode_h264(gray_images(30), gop=10), skip=(5, 6))])
    frames = _take(receiver, 20)
    assert [f.seq for f in frames] == [0, 1, 2, 3, 4, *range(10, 25)]
    stats = receiver.stats()
    assert stats["seq_gaps"] == 1 and stats["skipped_until_keyframe"] == 3


def test_the_pi_reconnecting_is_accepted_again():
    encoded = encode_h264(gray_images(10), gop=5)
    receiver, _ = _pair([frame_packets(encoded), frame_packets(encoded, t0_ns=T0_NS + 10**9)])
    frames = _take(receiver, 15)
    assert frames[-1].t >= (T0_NS + 10**9) / 1e9
    assert receiver.stats()["connects"] == 2 and receiver.stats()["reconnects"] == 1


def _connect_when_listening(port, timeout=5.0):
    deadline = time.monotonic() + timeout
    while True:
        try:
            return socket.create_connection(("127.0.0.1", port), timeout=timeout)
        except OSError:
            if time.monotonic() > deadline:
                raise
            time.sleep(0.01)


def test_a_silent_connection_is_dropped_for_the_next_one():
    port = free_port()
    receiver = FrontReceiver("127.0.0.1", port, rotate=0, read_timeout=0.3)
    frames = []
    reader = threading.Thread(target=lambda: frames.extend(_take(receiver, 5)), daemon=True)
    reader.start()
    stale = _connect_when_listening(port)  # a Pi that rebooted and left this behind: sends nothing
    try:
        FakePi(port, [frame_packets(encode_h264(gray_images(10)))])
        reader.join(timeout=10.0)
    finally:
        stale.close()
    assert not reader.is_alive()
    assert [f.seq for f in frames] == list(range(5))
    assert receiver.stats()["connects"] == 2


def _bad_pi(port, packets):
    """A peer that sends HELLO and `packets`, then ends its side cleanly."""
    from gymvision.live import wire

    from h264 import HELLO

    def run():
        conn = _connect_when_listening(port)
        try:
            conn.sendall(wire.encode(wire.json_packet(wire.HELLO, HELLO)))
            for packet in packets:
                conn.sendall(wire.encode(packet))
            conn.shutdown(socket.SHUT_WR)
            conn.settimeout(5.0)
            while conn.recv(4096):  # until the server drops us
                pass
        except OSError:
            pass
        finally:
            conn.close()

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    return thread


@pytest.mark.parametrize("payload", [b"{}", b"[1]", b'{"t0": "soon"}', b'{"t0": null}', b"not json", b"\xff"])
def test_a_malformed_pong_does_not_kill_the_listener(payload):
    from gymvision.live import wire

    port = free_port()
    receiver = FrontReceiver("127.0.0.1", port, rotate=0)
    frames = []
    reader = threading.Thread(target=lambda: frames.extend(_take(receiver, 5)), daemon=True)
    reader.start()
    _bad_pi(port, [wire.Packet(wire.PONG, payload, 1, T0_NS)]).join(timeout=10.0)
    FakePi(port, [frame_packets(encode_h264(gray_images(10)))])  # a good Pi reconnects
    reader.join(timeout=15.0)
    assert not reader.is_alive()
    assert [f.seq for f in frames] == list(range(5))
    assert receiver.stats()["connects"] == 2


def test_a_malformed_hello_or_a_failing_callback_drops_only_that_connection():
    from gymvision.live import wire

    calls = []

    def on_packet(packet):
        calls.append(packet.seq)
        if len(calls) == 1:
            raise RuntimeError("recorder hiccup")

    port = free_port()
    receiver = FrontReceiver("127.0.0.1", port, rotate=0, on_packet=on_packet)
    frames = []
    reader = threading.Thread(target=lambda: frames.extend(_take(receiver, 5)), daemon=True)
    reader.start()
    _bad_pi(port, [wire.Packet(wire.HELLO, b"[1]", 0, T0_NS)]).join(timeout=10.0)
    encoded = encode_h264(gray_images(10), gop=5)
    FakePi(port, [frame_packets(encoded), frame_packets(encoded)])
    reader.join(timeout=15.0)
    assert not reader.is_alive()
    assert len(frames) == 5
    assert "recorder hiccup" in receiver.stats()["last_error"]
    assert receiver.stats()["connects"] == 3


def test_ping_pong_measures_the_clock_offset():
    sessions = [frame_packets(encode_h264(gray_images(30)))]
    receiver, _ = _pair(sessions, ping_interval=0.05, interval=0.01, skew_ns=5_000_000)
    _take(receiver, 28)
    stats = receiver.stats()
    assert stats["clock_offset_ms"] == pytest.approx(5.0, abs=2.0)
    assert 0 <= stats["rtt_ms"] < 20


def test_the_clock_offset_starts_afresh_on_reconnect():
    import time as _time

    from gymvision.live import wire

    port = free_port()
    receiver = FrontReceiver("127.0.0.1", port, rotate=0, ping_interval=0.05)
    frames = []
    reader = threading.Thread(target=lambda: frames.extend(_take(receiver, 28)), daemon=True)
    reader.start()
    # a previous Pi whose clock was 10 s off, with a round trip that would beat any real one
    t0 = _time.time_ns() + 10**9
    stale = wire.json_packet(wire.PONG, {"t0": t0}, 1, t0 + 10**10)
    _bad_pi(port, [stale]).join(timeout=10.0)
    FakePi(port, [frame_packets(encode_h264(gray_images(30)))], interval=0.01, skew_ns=5_000_000)
    reader.join(timeout=15.0)
    assert len(frames) == 28
    assert receiver.stats()["clock_offset_ms"] == pytest.approx(5.0, abs=2.0)


def test_packets_reach_the_callback_without_decoding():
    packets = []

    def on_packet(packet):
        packets.append(packet)
        if len(packets) == 10:
            receiver.close()

    receiver, _ = _pair([frame_packets(encode_h264(gray_images(10)))], on_packet=on_packet, decode=False)
    assert _take(receiver, 1) == []
    assert [p.seq for p in packets] == list(range(10)) and packets[0].keyframe


def test_listens_only_while_iterated():
    port = free_port()
    receiver = FrontReceiver("127.0.0.1", port)
    reader = threading.Thread(target=lambda: list(receiver), daemon=True)
    reader.start()
    _connect_when_listening(port).close()
    receiver.close()
    reader.join(timeout=5.0)
    assert not reader.is_alive()
    with pytest.raises(OSError):
        socket.create_connection(("127.0.0.1", port), timeout=0.5)


def test_clock_offset_uses_the_fastest_round_trip():
    est = ClockOffsetEstimator(window=3)
    assert est.offset_ms is None
    est.add(0, 10_000_000, 30_000_000)  # rtt 30 ms, offset -5 ms
    est.add(100_000_000, 103_500_000, 102_000_000)  # rtt 2 ms, offset 2.5 ms
    assert est.offset_ms == pytest.approx(2.5) and est.rtt_ms == pytest.approx(2.0)


def test_open_source_parses_specs(tmp_path):
    side = open_source("v4l2:/dev/video0", rotate=90)
    assert isinstance(side, V4L2Source) and (side.width, side.height) == (1920, 1080)
    side = open_source("v4l2:/dev/video0", rotate=90, size=(1280, 720))
    assert (side.width, side.height) == (1280, 720)
    assert isinstance(open_source(f"file:{tmp_path / 'a.mp4'}", size=(1280, 720)), ReplaySource)  # v4l2: only
    front = open_source("listen:5800")
    assert isinstance(front, FrontReceiver) and (front.host, front.port) == ("0.0.0.0", 5800)
    front = open_source("listen:127.0.0.1:5801")
    assert (front.host, front.port) == ("127.0.0.1", 5801)
    assert isinstance(open_source(f"file:{tmp_path / 'a.mp4'}"), ReplaySource)
    with pytest.raises(ValueError, match="source"):
        open_source("rtsp://camera")
