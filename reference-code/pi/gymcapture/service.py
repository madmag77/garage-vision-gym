"""The capture client: connects to vision-live on the box and streams the camera while connected."""

from __future__ import annotations

import itertools
import socket
import threading
import time
from collections import deque
from collections.abc import Callable

from gymcapture import wire

DEFAULT_PORT = 5800
SNDBUF_BYTES = 256 * 1024  # ~0.25 s of 8 Mbit/s video in the kernel (Linux doubles it); the default holds seconds
MAX_AGE_S = 0.5  # a packet older than this when its turn to be sent comes is dropped, up to the next keyframe


class CameraStartError(RuntimeError):
    """The camera did not start (not connected, ribbon cable, busy, driver)."""


def parse_server(text: str) -> tuple[str, int]:
    host, sep, port = text.rpartition(":")
    return (host, int(port)) if sep else (text, DEFAULT_PORT)


class PacketQueue:
    """Bounded FIFO of FRAME packets. When it is full, everything queued is dropped and so is every packet up to the
    next keyframe: the server sees the gap in seq and resyncs there, instead of the Pi falling further behind."""

    def __init__(self, maxlen: int = 30) -> None:
        self.maxlen = maxlen
        self._q: deque[wire.Packet] = deque()
        self._cond = threading.Condition()
        self._dropping = False
        self.dropped = 0

    def put(self, packet: wire.Packet) -> None:
        with self._cond:
            if self._dropping and not packet.keyframe:
                self.dropped += 1
                return
            self._dropping = False
            if len(self._q) >= self.maxlen:
                self.dropped += len(self._q)
                self._q.clear()
                if not packet.keyframe:
                    self.dropped += 1
                    self._dropping = True
                    return
            self._q.append(packet)
            self._cond.notify()

    def drop_to_keyframe(self, taken: int = 0) -> None:
        """Drop everything queued, `taken` packets already taken out, and every packet up to the next keyframe."""
        with self._cond:
            self.dropped += len(self._q) + taken
            self._q.clear()
            self._dropping = True

    def get(self, timeout: float) -> wire.Packet | None:
        with self._cond:
            self._cond.wait_for(lambda: self._q, timeout)
            return self._q.popleft() if self._q else None


class CaptureClient:
    """Connect to host:port (vision-live listens there while it wants the front camera), start the camera, send
    HELLO and one FRAME packet per encoded frame, answer PINGs. When the connection ends, stop the camera and
    reconnect with backoff: the camera never runs without a server to send to.

    `source` has start(on_packet) -> hello dict, calling on_packet(payload, keyframe, timestamp_ns) from its own
    thread, and stop(). A server that sends nothing (not even its 1 s PINGs) for io_timeout is taken as gone; TCP
    keepalive and TCP_USER_TIMEOUT catch a vanished box sooner.

    Latency, not completeness: the socket's send buffer is kept small (sndbuf_bytes) so video cannot pile up in the
    kernel (the default buffer holds about 4 s at 8 Mbit/s), and a packet older than max_age_s (its timestamp against
    clock_ns) is dropped together with everything up to the next keyframe. A camera that fails to start is logged
    and retried with its own backoff (camera_backoff), dropping the connection in between.

    A connection is always ended with a half-close: FIN after the last packet, then close once the server has
    closed too (or after close_timeout), so the last frames are not lost to a TCP reset."""

    def __init__(
        self,
        source,
        host: str,
        port: int = DEFAULT_PORT,
        queue_packets: int = 30,
        backoff: tuple[float, float] = (0.5, 5.0),
        camera_backoff: tuple[float, float] = (2.0, 30.0),
        max_age_s: float | None = MAX_AGE_S,
        sndbuf_bytes: int = SNDBUF_BYTES,
        connect_timeout: float = 3.0,
        io_timeout: float = 5.0,
        close_timeout: float = 2.0,
        status_seconds: float = 60.0,
        clock_ns: Callable[[], int] = time.time_ns,
        log: Callable[[str], None] = lambda msg: print(msg, flush=True),
    ) -> None:
        self.source, self.host, self.port = source, host, port
        self.queue_packets, self.backoff, self.camera_backoff = queue_packets, backoff, camera_backoff
        self.max_age_ns = None if max_age_s is None else round(max_age_s * 1e9)
        self.sndbuf_bytes = sndbuf_bytes
        self.connect_timeout, self.io_timeout, self.status_seconds = connect_timeout, io_timeout, status_seconds
        self.close_timeout = close_timeout
        self._clock_ns, self.log = clock_ns, log
        self._stop = threading.Event()
        self._sock: socket.socket | None = None
        self._queue: PacketQueue | None = None
        self._dropped_before = 0
        self.connects = 0
        self.connect_failures = 0
        self.camera_failures = 0
        self.sent = 0

    @property
    def dropped(self) -> int:
        queue = self._queue
        return self._dropped_before + (queue.dropped if queue is not None else 0)

    def stop(self) -> None:
        """Stop streaming. The connection ends cleanly (see _end) within about io_timeout + close_timeout."""
        self._stop.set()

    def _connect(self) -> socket.socket:
        sock = socket.create_connection((self.host, self.port), timeout=self.connect_timeout)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, self.sndbuf_bytes)
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
        for name, value in (("TCP_KEEPIDLE", 2), ("TCP_KEEPINTVL", 1), ("TCP_KEEPCNT", 3), ("TCP_USER_TIMEOUT", 3000)):
            if hasattr(socket, name):  # Linux; macOS lacks some (tests)
                sock.setsockopt(socket.IPPROTO_TCP, getattr(socket, name), value)
        sock.settimeout(self.io_timeout)
        return sock

    def run(self) -> None:
        delay, camera_delay = self.backoff[0], self.camera_backoff[0]
        while not self._stop.is_set():
            try:
                sock = self._connect()
            except OSError as exc:
                self.connect_failures += 1
                if self.connect_failures == 1 or self.connect_failures % 60 == 0:
                    self.log(f"waiting for vision-live at {self.host}:{self.port} ({exc}); camera off")
                self._stop.wait(delay)
                delay = min(delay * 2, self.backoff[1])
                continue
            delay = self.backoff[0]
            self._sock = sock
            self.connects += 1
            self.log(f"connected to {self.host}:{self.port}; camera on")
            failed: CameraStartError | None = None
            try:
                self._session(sock)
            except CameraStartError as exc:
                failed = exc
            except (OSError, ValueError) as exc:
                self.log(f"connection ended: {type(exc).__name__}: {exc}")
            finally:
                self._sock = None
                sock.close()
            if failed is not None:  # the server sees the connection close; try again later, less and less often
                self.log(
                    f"camera failed to start ({failed}); check the ribbon cable and that nothing else uses the camera "
                    f"(rpicam-hello --list-cameras); retrying in {camera_delay:g} s"
                )
                self._stop.wait(camera_delay)
                camera_delay = min(camera_delay * 2, self.camera_backoff[1])
                continue
            camera_delay = self.camera_backoff[0]
            self.log(f"camera off (sent {self.sent}, dropped {self.dropped})")
            self._stop.wait(self.backoff[0])

    def _session(self, sock: socket.socket) -> None:
        queue = PacketQueue(self.queue_packets)
        self._queue = queue
        seq = itertools.count()
        lock, done, closing = threading.Lock(), threading.Event(), threading.Event()

        def on_packet(payload: bytes, keyframe: bool, timestamp_ns: int) -> None:
            flags = wire.FLAG_KEYFRAME if keyframe else 0
            queue.put(wire.Packet(wire.FRAME, payload, next(seq), timestamp_ns, flags))

        # Read from the start: vision-live sends its first PING before it sees a HELLO, and a PING left unread when
        # the socket closes turns the clean end into a reset.
        reader = threading.Thread(target=self._answer_pings, args=(sock, lock, done, closing), daemon=True)
        reader.start()
        try:
            try:
                hello = self.source.start(on_packet)
            except Exception as exc:  # Picamera2 raises RuntimeError, IndexError (no camera), OSError, ...
                self.camera_failures += 1  # counted now; the connection's clean end comes after
                raise CameraStartError(f"{type(exc).__name__}: {exc}") from exc
            try:
                self._stream(sock, queue, hello, lock, done)
            finally:
                self.source.stop()
        finally:
            self._end(sock, lock, done, closing, reader)
            self._dropped_before += queue.dropped
            self._queue = None

    def _stream(self, sock: socket.socket, queue: PacketQueue, hello: dict, lock: threading.Lock, done) -> None:
        last_status = time.monotonic()
        with lock:
            sock.sendall(wire.encode(wire.json_packet(wire.HELLO, hello)))
        while not (self._stop.is_set() or done.is_set()):
            packet = queue.get(0.2)
            if packet is not None and self.max_age_ns is not None:
                if self._clock_ns() - packet.timestamp_ns > self.max_age_ns:  # too old to be live
                    queue.drop_to_keyframe(taken=1)
                    packet = None
            if packet is not None:
                with lock:
                    sock.sendall(wire.encode(packet))
                self.sent += 1
            if time.monotonic() - last_status >= self.status_seconds:
                self.log(f"streaming: sent {self.sent}, dropped {self.dropped}")
                last_status = time.monotonic()

    def _end(self, sock: socket.socket, lock: threading.Lock, done, closing, reader: threading.Thread) -> None:
        """End the connection cleanly: half-close (a FIN after the last packet), keep reading until the server has
        closed too, then close. Closing straight away with a PING still unread would send a reset, and the server's
        kernel would throw away the last frames before vision-live has read them. A server that has not closed
        within close_timeout is cut off."""
        with lock:  # no PONG after the FIN
            closing.set()
            try:
                sock.shutdown(socket.SHUT_WR)
            except OSError:
                pass
        if not done.wait(self.close_timeout):
            try:
                sock.shutdown(socket.SHUT_RDWR)  # wake the reader, so it is gone before the socket is closed
            except OSError:
                pass
        reader.join(1.0)

    def _answer_pings(self, sock: socket.socket, lock: threading.Lock, done: threading.Event, closing) -> None:
        try:
            while (packet := wire.read_packet(sock)) is not None:
                if packet.kind == wire.PING:
                    t1 = self._clock_ns()
                    with lock:
                        if not closing.is_set():
                            pong = wire.json_packet(wire.PONG, {"t0": packet.timestamp_ns}, packet.seq, t1)
                            sock.sendall(wire.encode(pong))
        except (OSError, ValueError):
            pass
        finally:
            done.set()
