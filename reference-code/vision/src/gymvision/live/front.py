"""The server end of the front-camera link: listen for the Pi, read timestamped H.264 packets, decode them."""

from __future__ import annotations

import logging
import socket
import threading
import time
from collections import deque
from collections.abc import Callable, Iterator

import av

from gymvision.live import wire
from gymvision.live.frames import Frame
from gymvision.video import prepare_frame

log = logging.getLogger(__name__)


class ClockOffsetEstimator:
    """NTP-style offset of the Pi's clock from the server's, from PING/PONG round trips: offset = t1 - (t0 + t2) / 2
    where t0 = server send, t1 = Pi receive, t2 = server receive (ns). The sample with the shortest round trip in the
    last `window` is the least disturbed by queueing. A diagnostic: frames are stamped by the Pi's chrony-synced
    clock, not corrected by this."""

    def __init__(self, window: int = 30) -> None:
        self._samples: deque[tuple[int, int]] = deque(maxlen=window)  # (rtt, offset)

    def add(self, t0: int, t1: int, t2: int) -> None:
        self._samples.append((t2 - t0, t1 - (t0 + t2) // 2))

    def _best(self):
        return min(self._samples) if self._samples else None

    @property
    def offset_ms(self) -> float | None:
        best = self._best()
        return None if best is None else best[1] / 1e6

    @property
    def rtt_ms(self) -> float | None:
        best = self._best()
        return None if best is None else best[0] / 1e6


class FrontReceiver:
    """Iterable of decoded front-camera Frames. While iterated, listens on host:port for the Pi capture service,
    which connects (and reconnects) to the server and runs its camera only while connected: closing the receiver
    closes the listening socket, so the Pi's attempts are refused and its camera stays off.

    One Pi at a time: a connection that sends nothing for `read_timeout` (a Pi that rebooted leaves a half-open one
    behind) is dropped and the next one waiting is accepted. After a gap in the frame sequence (the Pi dropped
    packets under back-pressure) or a decode error, packets are skipped up to the next keyframe. on_packet gets each
    accepted FRAME packet (raw recording); decode=False only does that and yields nothing.

    Whatever goes wrong inside one connection (a malformed packet, a decode or on_packet failure) is logged, kept in
    last_error, and drops that connection only: the listener stays up for the Pi to reconnect."""

    def __init__(
        self,
        host: str = "0.0.0.0",
        port: int = 5800,
        rotate: int = 90,
        read_timeout: float = 2.0,
        ping_interval: float = 1.0,
        on_packet: Callable[[wire.Packet], None] | None = None,
        decode: bool = True,
        accept_poll: float = 0.2,
    ) -> None:
        self.host, self.port, self.rotate = host, port, rotate
        self.read_timeout, self.ping_interval, self.accept_poll = read_timeout, ping_interval, accept_poll
        self.on_packet, self.decode = on_packet, decode
        self.clock = ClockOffsetEstimator()
        self.hello: dict = {}
        self.last_error: str | None = None
        self.peer: str | None = None
        self.connected = False
        self._stop = threading.Event()
        self._sock: socket.socket | None = None
        self._srv: socket.socket | None = None
        self._ping_seq = 0
        self._stats = dict.fromkeys(
            (
                "connects",
                "reconnects",
                "frames",
                "packets",
                "seq_gaps",
                "skipped_until_keyframe",
                "decode_errors",
                "bad_pongs",
            ),
            0,
        )
        self._stats["decode_lag"] = 0

    def stats(self) -> dict:
        return {
            **self._stats,
            "connected": self.connected,
            "peer": self.peer,
            "clock_offset_ms": self.clock.offset_ms,
            "rtt_ms": self.clock.rtt_ms,
            "last_error": self.last_error,
        }

    def close(self) -> None:
        self._stop.set()
        for s in (self._sock, self._srv):
            if s is not None:
                try:
                    s.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass

    def __iter__(self) -> Iterator[Frame]:
        srv = socket.create_server((self.host, self.port))  # SO_REUSEADDR on POSIX
        srv.settimeout(self.accept_poll)
        self._srv = srv
        try:
            while not self._stop.is_set():
                try:
                    sock, addr = srv.accept()
                except TimeoutError:
                    continue
                except OSError:
                    if self._stop.is_set():
                        return
                    raise
                self._sock, self.peer, self.connected = sock, addr[0], True
                self.clock, self.hello = ClockOffsetEstimator(), {}  # a new Pi (or a rebooted one): a new clock
                self._stats["connects"] += 1
                try:
                    sock.settimeout(self.read_timeout)
                    sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                    yield from self._session(sock)
                except Exception as exc:  # one bad session must not close the listener
                    self.last_error = f"{type(exc).__name__}: {exc}"
                    log.warning("front camera connection from %s dropped: %s", self.peer, self.last_error)
                finally:
                    self.connected, self._sock = False, None
                    sock.close()
                if not self._stop.is_set():
                    self._stats["reconnects"] += 1
        finally:
            self._srv = None
            srv.close()

    def _new_codec(self):
        codec = av.CodecContext.create("h264", "r")
        codec.options = {"flags": "+low_delay"}
        codec.thread_count = 1  # frame threading would hold frames back
        return codec

    def _session(self, sock: socket.socket) -> Iterator[Frame]:
        codec, last_seq, need_key = None, None, True
        pending: dict[int, int] = {}  # seq -> timestamp_ns of packets in the decoder without a frame out yet
        last_ping = -float("inf")
        while not self._stop.is_set():
            now = time.monotonic()
            if now - last_ping >= self.ping_interval:
                self._ping_seq += 1
                sock.sendall(wire.encode(wire.Packet(wire.PING, seq=self._ping_seq, timestamp_ns=time.time_ns())))
                last_ping = now
            packet = wire.read_packet(sock)
            if packet is None:
                return
            if packet.kind == wire.HELLO:
                hello = wire.packet_json(packet)
                if not isinstance(hello, dict):
                    raise ValueError(f"HELLO payload is not an object: {hello!r:.80}")
                self.hello = hello
                codec = self._new_codec() if self.decode else None
                last_seq, need_key = None, True
                pending.clear()
            elif packet.kind == wire.PONG:
                t0 = _pong_t0(packet)
                if t0 is None:
                    self._stats["bad_pongs"] += 1
                    self.last_error = f"malformed PONG payload {packet.payload[:80]!r}"
                else:
                    self.clock.add(t0, packet.timestamp_ns, time.time_ns())
            elif packet.kind == wire.FRAME:
                if last_seq is not None and packet.seq != last_seq + 1:
                    self._stats["seq_gaps"] += 1
                    need_key = True
                last_seq = packet.seq
                if need_key and not packet.keyframe:
                    self._stats["skipped_until_keyframe"] += 1
                    continue
                need_key = False
                self._stats["packets"] += 1
                if self.on_packet is not None:
                    self.on_packet(packet)
                if codec is None:
                    continue
                try:
                    decoded = self._decode(codec, packet, pending)
                except av.error.FFmpegError:
                    self._stats["decode_errors"] += 1
                    need_key = True
                    continue
                for seq, t, image in decoded:
                    self._stats["frames"] += 1
                    yield Frame(t, image, seq)

    def _decode(self, codec, packet: wire.Packet, pending: dict[int, int]):
        av_packet = av.Packet(packet.payload)
        av_packet.pts = packet.seq
        pending[packet.seq] = packet.timestamp_ns
        out = []
        for frame in codec.decode(av_packet):
            seq = frame.pts if frame.pts in pending else min(pending)
            for old in [s for s in pending if s < seq]:
                del pending[old]
            ts = pending.pop(seq)
            out.append((seq, ts / 1e9, prepare_frame(frame.to_ndarray(format="bgr24"), self.rotate)))
        self._stats["decode_lag"] = len(pending)  # should stay 0: one frame out per packet in
        return out


def _pong_t0(packet: wire.Packet) -> int | None:
    """The PING send time a PONG echoes back, or None when the payload is not {"t0": <int ns>}."""
    try:
        payload = wire.packet_json(packet)
    except ValueError:  # not UTF-8 / not JSON
        return None
    t0 = payload.get("t0") if isinstance(payload, dict) else None
    return t0 if isinstance(t0, int) and not isinstance(t0, bool) else None
