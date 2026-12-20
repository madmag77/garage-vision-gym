import socket
from pathlib import Path

import pytest

from gymvision.live import wire

PI_COPY = Path(__file__).resolve().parents[2] / "pi" / "gymcapture" / "wire.py"


@pytest.fixture
def pair():
    a, b = socket.socketpair()
    a.settimeout(2.0)
    b.settimeout(2.0)
    with a, b:
        yield a, b


def test_packets_round_trip_over_a_socket(pair):
    a, b = pair
    sent = [
        wire.json_packet(wire.HELLO, {"camera": "front", "width": 1296, "height": 2304, "fps": 30, "codec": "h264"}),
        wire.Packet(wire.FRAME, b"\x00\x00\x00\x01" + bytes(5000), 7, 1_763_400_000_123_456_789, wire.FLAG_KEYFRAME),
        wire.Packet(wire.PING, seq=3, timestamp_ns=42),
    ]
    a.sendall(b"".join(wire.encode(p) for p in sent))
    a.close()
    got = [wire.read_packet(b) for _ in range(3)]
    assert got == sent
    assert got[1].keyframe and not got[2].keyframe
    assert wire.packet_json(got[0])["width"] == 1296
    assert wire.read_packet(b) is None  # clean end between packets


def test_a_stream_cut_inside_a_packet_is_an_error(pair):
    a, b = pair
    a.sendall(wire.encode(wire.Packet(wire.FRAME, bytes(100)))[:60])
    a.close()
    with pytest.raises(ConnectionError):
        wire.read_packet(b)


def test_bytes_that_are_not_the_protocol_are_rejected(pair):
    a, b = pair
    a.sendall(b"GET / HTTP/1.1\r\nHost: x\r\n\r\n")
    with pytest.raises(ValueError, match="magic"):
        wire.read_packet(b)


def test_header_is_24_bytes_and_payloads_are_bounded():
    assert wire.HEADER.size == 24
    with pytest.raises(ValueError):
        wire.encode(wire.Packet(wire.FRAME, bytes(wire.MAX_PAYLOAD + 1)))


@pytest.mark.skipif(not PI_COPY.exists(), reason="pi/ is not in this checkout (Docker build context)")
def test_the_pi_copy_is_identical():
    assert PI_COPY.read_bytes() == Path(wire.__file__).read_bytes()
