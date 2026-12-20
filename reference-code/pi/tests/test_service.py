import socket
import threading
import time

import pytest

from gymcapture import wire
from gymcapture.service import SNDBUF_BYTES, CaptureClient, PacketQueue, parse_server


def _pkt(seq, key=False):
    return wire.Packet(wire.FRAME, b"x", seq, 0, wire.FLAG_KEYFRAME if key else 0)


def test_queue_drops_to_the_next_keyframe_when_full():
    q = PacketQueue(maxlen=3)
    for i in range(3):
        q.put(_pkt(i, key=i == 0))
    q.put(_pkt(3))  # full: the queued packets and this one go, and it drops until a keyframe
    q.put(_pkt(4))
    q.put(_pkt(5, key=True))
    q.put(_pkt(6))
    assert [q.get(0.01).seq for _ in range(2)] == [5, 6]
    assert q.get(0.01) is None and q.dropped == 5


def test_parse_server():
    assert parse_server("192.0.2.1") == ("192.0.2.1", 5800)
    assert parse_server("box.lan:6000") == ("box.lan", 6000)


class FakeCamera:
    """Calls on_packet(payload, keyframe, timestamp_ns) every `interval` seconds while started; frames are stamped
    `age_s` before now."""

    def __init__(self, interval=0.005, gop=5, payload_size=0, age_s=0.0):
        self.interval, self.gop, self.payload_size, self.age_ns = interval, gop, payload_size, round(age_s * 1e9)
        self.starts = self.stops = 0
        self._stop = threading.Event()

    def start(self, on_packet):
        self.starts += 1
        self._stop.clear()

        def run():
            i = 0
            while not self._stop.wait(self.interval):
                payload = bytes(self.payload_size) if self.payload_size else b"frame%d" % i
                on_packet(payload, i % self.gop == 0, time.time_ns() - self.age_ns)
                i += 1

        self._thread = threading.Thread(target=run, daemon=True)
        self._thread.start()
        return {"camera": "front", "width": 1920, "height": 1080, "fps": 30, "codec": "h264"}

    def stop(self):
        self.stops += 1
        self._stop.set()
        self._thread.join(1.0)

    @property
    def running(self):
        return self.starts > self.stops


class Server:
    def __init__(self):
        self.srv = socket.create_server(("127.0.0.1", 0))
        self.srv.settimeout(5.0)
        self.port = self.srv.getsockname()[1]

    def accept(self):
        conn, _ = self.srv.accept()
        conn.settimeout(5.0)
        return conn


def _client(port, camera, **kwargs):
    client = CaptureClient(camera, "127.0.0.1", port, backoff=(0.05, 0.1), log=lambda msg: None, **kwargs)
    threading.Thread(target=client.run, daemon=True).start()
    return client


def _wait(cond, timeout=3.0):
    deadline = time.monotonic() + timeout
    while not cond():
        if time.monotonic() > deadline:
            return False
        time.sleep(0.01)
    return True


def test_streams_while_connected_and_turns_the_camera_off_after():
    srv, camera = Server(), FakeCamera()
    client = _client(srv.port, camera)
    conn = srv.accept()
    hello = wire.read_packet(conn)
    assert hello.kind == wire.HELLO and wire.packet_json(hello)["width"] == 1920
    frames = [wire.read_packet(conn) for _ in range(6)]
    assert [f.seq for f in frames] == list(range(6))
    assert frames[0].keyframe and frames[5].keyframe and not frames[1].keyframe
    assert frames[0].timestamp_ns < frames[1].timestamp_ns <= time.time_ns()
    assert camera.running
    conn.close()
    assert _wait(lambda: not camera.running)
    conn = srv.accept()  # it reconnects, and the camera comes back on
    assert wire.read_packet(conn).kind == wire.HELLO
    assert _wait(lambda: camera.starts == 2)
    client.stop()
    conn.close()


def test_answers_pings_with_its_clock():
    srv, camera = Server(), FakeCamera()
    client = _client(srv.port, camera, clock_ns=lambda: 777)
    conn = srv.accept()
    conn.sendall(wire.encode(wire.Packet(wire.PING, seq=9, timestamp_ns=123)))
    while (packet := wire.read_packet(conn)).kind != wire.PONG:
        pass
    assert packet.seq == 9 and packet.timestamp_ns == 777 and wire.packet_json(packet) == {"t0": 123}
    client.stop()
    conn.close()


def test_the_camera_stays_off_while_nobody_listens():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    camera = FakeCamera()
    client = _client(port, camera)
    time.sleep(0.4)
    assert camera.starts == 0 and client.connect_failures >= 2
    client.stop()


def test_a_server_that_stops_reading_gets_packets_dropped_not_queued():
    srv, camera = Server(), FakeCamera(interval=0.001, payload_size=20_000)
    client = _client(srv.port, camera, queue_packets=5)
    conn = srv.accept()  # never read
    assert _wait(lambda: client.dropped > 50, timeout=5.0)
    client.stop()
    conn.close()


def test_the_send_buffer_is_small_so_video_cannot_pile_up_in_the_kernel():
    srv, camera = Server(), FakeCamera()
    client = _client(srv.port, camera)
    conn = srv.accept()
    assert _wait(lambda: client._sock is not None)
    assert client._sock.getsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF) <= 2 * SNDBUF_BYTES  # Linux doubles it
    client.stop()
    conn.close()


def test_packets_too_old_to_be_live_are_dropped_up_to_a_keyframe():
    srv, camera = Server(), FakeCamera(age_s=2.0)  # every frame is already 2 s old when its turn comes
    client = _client(srv.port, camera, max_age_s=0.5)
    conn = srv.accept()
    assert wire.read_packet(conn).kind == wire.HELLO
    assert _wait(lambda: client.dropped > 20)
    conn.settimeout(0.3)
    with pytest.raises(TimeoutError):
        wire.read_packet(conn)  # nothing stale was sent
    assert client.sent == 0
    client.stop()
    conn.close()


class BrokenCamera(FakeCamera):
    def start(self, on_packet):
        self.starts += 1
        raise RuntimeError("no cameras available")


def test_a_camera_that_fails_to_start_is_logged_and_retried_with_backoff():
    srv, camera, logs = Server(), BrokenCamera(), []
    client = CaptureClient(
        camera, "127.0.0.1", srv.port, backoff=(0.05, 0.1), camera_backoff=(0.05, 0.2), log=logs.append
    )
    threading.Thread(target=client.run, daemon=True).start()
    for _ in range(3):
        conn = srv.accept()  # connects, the camera fails, it hangs up and tries again later
        assert wire.read_packet(conn) is None  # closed without a HELLO
        conn.close()
    assert camera.starts >= 3 and client.camera_failures >= 3
    assert any("camera failed to start" in m and "no cameras available" in m for m in logs)
    client.stop()


def test_ending_a_connection_half_closes_and_waits_for_the_server_to_close():
    srv, camera = Server(), FakeCamera()
    client = _client(srv.port, camera, close_timeout=5.0)
    conn = srv.accept()
    conn.sendall(wire.encode(wire.Packet(wire.PING, seq=1, timestamp_ns=1)))  # vision-live pings first
    assert _wait(lambda: client.sent >= 5)
    client.stop()
    packets = []
    while (packet := wire.read_packet(conn)) is not None:  # a reset instead of a FIN would raise here
        packets.append(packet)
    assert [p.seq for p in packets if p.kind == wire.FRAME] == list(range(client.sent))  # nothing lost at the end
    # Half-closed, not closed: what the server still sends is read, not answered with a reset.
    conn.sendall(wire.encode(wire.Packet(wire.PING, seq=2, timestamp_ns=2)))
    time.sleep(0.2)
    assert conn.recv(1) == b"" and client._sock is not None
    conn.close()
    assert _wait(lambda: client._sock is None)  # closed once the server has


def test_a_server_that_never_closes_is_given_up_on_after_the_close_timeout():
    srv, camera = Server(), FakeCamera()
    client = _client(srv.port, camera, close_timeout=0.3)
    conn = srv.accept()
    assert _wait(lambda: client.sent >= 2)
    client.stop()
    while wire.read_packet(conn) is not None:
        pass
    assert _wait(lambda: client._sock is None, timeout=2.0)
    conn.close()
