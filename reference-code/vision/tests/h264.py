"""H.264 test helpers: encode frames with PyAV, and a fake Pi capture service that connects like the real one."""

from __future__ import annotations

import socket
import threading
import time
from fractions import Fraction

import av
import numpy as np

from gymvision.live import wire

T0_NS = 1_763_400_000_000_000_000
HELLO = {"camera": "front", "width": 64, "height": 48, "fps": 30, "codec": "h264"}


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def gray_images(n: int, size=(64, 48)) -> list[np.ndarray]:
    """Frames told apart by brightness: 20 + 7 i."""
    w, h = size
    return [np.full((h, w, 3), 20 + 7 * i, np.uint8) for i in range(n)]


def encode_h264(images, fps: int = 30, gop: int = 15) -> list[tuple[bytes, bool]]:
    """One Annex-B access unit per image, (bytes, keyframe), no B-frames: like the Pi's hardware encoder."""
    h, w = images[0].shape[:2]
    codec = av.CodecContext.create("libx264", "w")
    codec.width, codec.height, codec.pix_fmt = w, h, "yuv420p"
    codec.time_base = Fraction(1, fps)
    codec.framerate = Fraction(fps, 1)
    codec.options = {
        "preset": "ultrafast",
        "tune": "zerolatency",
        "x264-params": f"keyint={gop}:min-keyint={gop}:scenecut=0:bframes=0",
    }
    out = []
    for i, image in enumerate(images):
        frame = av.VideoFrame.from_ndarray(image, format="bgr24").reformat(format="yuv420p")
        frame.pts = i
        out += [(bytes(p), p.is_keyframe) for p in codec.encode(frame)]
    out += [(bytes(p), p.is_keyframe) for p in codec.encode(None)]
    assert len(out) == len(images), "expected one packet per frame (zerolatency)"
    return out


def frame_packets(encoded, t0_ns: int = T0_NS, fps: int = 30, skip=()) -> list[wire.Packet]:
    return [
        wire.Packet(wire.FRAME, data, i, t0_ns + round(i * 1e9 / fps), wire.FLAG_KEYFRAME if key else 0)
        for i, (data, key) in enumerate(encoded)
        if i not in skip
    ]


class FakePi:
    """Connects to 127.0.0.1:port like the Pi capture service, retrying until the server listens. Per session: one
    connection, HELLO, then the session's packets `interval` seconds apart. Every session but the last ends by closing
    the connection; the last stays open until the server leaves. PINGs get PONGs stamped with this side's time plus
    `skew_ns`."""

    def __init__(self, port: int, sessions, interval: float = 0.0, skew_ns: int = 0, hello=HELLO) -> None:
        self.port, self.sessions, self.interval, self.skew_ns, self.hello = port, sessions, interval, skew_ns, hello
        self.connections = 0
        threading.Thread(target=self._run, daemon=True).start()

    def _connect(self) -> socket.socket:
        deadline = time.monotonic() + 10.0
        while True:
            try:
                return socket.create_connection(("127.0.0.1", self.port), timeout=5.0)
            except OSError:
                if time.monotonic() > deadline:
                    raise
                time.sleep(0.02)

    def _run(self) -> None:
        for n, session in enumerate(self.sessions):
            try:
                conn = self._connect()
            except OSError:
                return
            self.connections += 1
            lock, gone = threading.Lock(), threading.Event()
            threading.Thread(target=self._answer_pings, args=(conn, lock, gone), daemon=True).start()
            try:
                with lock:
                    conn.sendall(wire.encode(wire.json_packet(wire.HELLO, self.hello)))
                for packet in session:
                    if self.interval:
                        time.sleep(self.interval)
                    with lock:
                        conn.sendall(wire.encode(packet))
                if n == len(self.sessions) - 1:
                    gone.wait(30.0)
                else:
                    # End like a clean disconnect: FIN after the last packet, then close once the server has closed
                    # too. Closing with a PING still unread would send a RST that discards frames the server has
                    # not read yet.
                    with lock:
                        conn.shutdown(socket.SHUT_WR)
                    gone.wait(5.0)
            except OSError:
                pass
            finally:
                conn.close()

    def _answer_pings(self, conn, lock, gone) -> None:
        try:
            while (packet := wire.read_packet(conn)) is not None:
                if packet.kind == wire.PING:
                    pong = wire.json_packet(
                        wire.PONG, {"t0": packet.timestamp_ns}, packet.seq, time.time_ns() + self.skew_ns
                    )
                    with lock:
                        conn.sendall(wire.encode(pong))
        except (OSError, ValueError):
            pass
        finally:
            gone.set()
