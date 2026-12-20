"""Front-camera wire protocol between the Pi capture service and the server.

Kept byte-identical in vision/src/gymvision/live/wire.py and pi/gymcapture/wire.py (a test checks): stdlib only.

Every message is a 24-byte header and a payload, network byte order:
  magic b"GYMF" | version u8 | kind u8 | flags u16 | seq u32 | timestamp_ns i64 | length u32
- HELLO (Pi -> server, first on each connection): JSON {"camera", "width", "height", "fps", "codec"}.
- FRAME (Pi -> server): one encoded H.264 frame (Annex B). seq counts frames from 0 on each connection;
  timestamp_ns is the frame's sensor time on the Pi's CLOCK_REALTIME (chrony-synced to the server).
  flags bit 0: keyframe (IDR with SPS/PPS: decoding can start here).
- PING (server -> Pi): timestamp_ns = the server's send time t0; seq numbers the pings.
- PONG (Pi -> server): the PING's seq; timestamp_ns = the Pi's time t1 on receipt; payload JSON {"t0": t0}.
"""

from __future__ import annotations

import json
import struct
from dataclasses import dataclass

MAGIC = b"GYMF"
VERSION = 1
HEADER = struct.Struct("!4sBBHIqI")
HELLO, FRAME, PING, PONG = 1, 2, 3, 4
KINDS = {HELLO: "hello", FRAME: "frame", PING: "ping", PONG: "pong"}
FLAG_KEYFRAME = 1
MAX_PAYLOAD = 8 * 1024 * 1024


@dataclass(frozen=True)
class Packet:
    kind: int
    payload: bytes = b""
    seq: int = 0
    timestamp_ns: int = 0
    flags: int = 0

    @property
    def keyframe(self) -> bool:
        return bool(self.flags & FLAG_KEYFRAME)


def encode(packet: Packet) -> bytes:
    if packet.kind not in KINDS:
        raise ValueError(f"unknown packet kind {packet.kind}")
    if len(packet.payload) > MAX_PAYLOAD:
        raise ValueError(f"payload of {len(packet.payload)} bytes exceeds {MAX_PAYLOAD}")
    head = HEADER.pack(
        MAGIC, VERSION, packet.kind, packet.flags, packet.seq & 0xFFFFFFFF, packet.timestamp_ns, len(packet.payload)
    )
    return head + packet.payload


def _recv_exact(sock, n: int) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            break
        buf += chunk
    return bytes(buf)


def read_packet(sock) -> Packet | None:
    """The next packet; None on a clean end of stream between packets. Raises ConnectionError when the stream ends
    inside a packet, ValueError on bytes that are not this protocol, and the socket's own timeout errors."""
    head = _recv_exact(sock, HEADER.size)
    if not head:
        return None
    if len(head) < HEADER.size:
        raise ConnectionError("stream ended inside a packet header")
    magic, version, kind, flags, seq, timestamp_ns, length = HEADER.unpack(head)
    if magic != MAGIC:
        raise ValueError(f"bad magic {magic!r}: not a gym-app capture stream")
    if version != VERSION:
        raise ValueError(f"wire version {version}, expected {VERSION}")
    if kind not in KINDS:
        raise ValueError(f"unknown packet kind {kind}")
    if length > MAX_PAYLOAD:
        raise ValueError(f"payload of {length} bytes exceeds {MAX_PAYLOAD}")
    payload = _recv_exact(sock, length)
    if len(payload) < length:
        raise ConnectionError("stream ended inside a packet payload")
    return Packet(kind, payload, seq, timestamp_ns, flags)


def json_packet(kind: int, data: dict, seq: int = 0, timestamp_ns: int = 0) -> Packet:
    return Packet(kind, json.dumps(data, separators=(",", ":")).encode(), seq, timestamp_ns)


def packet_json(packet: Packet) -> dict:
    return json.loads(packet.payload.decode()) if packet.payload else {}
