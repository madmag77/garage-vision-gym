"""Packet sources for the capture client: the Camera Module 3 Wide (Picamera2) and a video file (bring-up, replay)."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from fractions import Fraction
from pathlib import Path

from gymcapture.clock import MonoToRealtime

OnPacket = Callable[[bytes, bool, int], None]
SENSOR_MODE = (2304, 1296)  # IMX708 2x2 binned: the full field of view at up to 56 fps


class PicameraSource:
    """Camera Module 3 Wide through Picamera2: 1920x1080 scaled from the binned full-FOV sensor mode, H.264 in the
    Pi's hardware encoder (SPS/PPS repeated on every I-frame, one every `iperiod` frames), fixed frame rate, exposure,
    gain and focus. Frames are stamped with their sensor timestamp (CLOCK_MONOTONIC) mapped to CLOCK_REALTIME;
    stamp="arrival" uses the time the encoded frame arrived instead (a fallback if the sensor stamp turns out wrong;
    `--selftest` tells)."""

    def __init__(
        self,
        width: int = 1920,
        height: int = 1080,
        fps: int = 30,
        bitrate: int = 8_000_000,
        iperiod: int = 15,
        exposure_us: int = 4000,
        gain: float = 4.0,
        lens_position: float | None = 0.9,
        stamp: str = "sensor",
    ) -> None:
        if stamp not in ("sensor", "arrival"):
            raise ValueError(f"stamp must be sensor or arrival, got {stamp!r}")
        self.width, self.height, self.fps, self.bitrate, self.iperiod = width, height, fps, bitrate, iperiod
        self.exposure_us, self.gain, self.lens_position, self.stamp = exposure_us, gain, lens_position, stamp
        self._to_realtime = MonoToRealtime()
        self._cam = None

    def start(self, on_packet: OnPacket) -> dict:
        from libcamera import controls
        from picamera2 import Picamera2
        from picamera2.encoders import H264Encoder
        from picamera2.outputs import Output

        frame_us = round(1e6 / self.fps)
        ctrl = {
            "FrameDurationLimits": (frame_us, frame_us),
            "AeEnable": False,
            "ExposureTime": self.exposure_us,
            "AnalogueGain": self.gain,
        }
        if self.lens_position is not None:
            ctrl |= {"AfMode": controls.AfModeEnum.Manual, "LensPosition": self.lens_position}
        cam = Picamera2()  # raises (IndexError, RuntimeError) when no camera is connected
        try:
            config = cam.create_video_configuration(
                main={"size": (self.width, self.height), "format": "YUV420"},
                sensor={"output_size": SENSOR_MODE},
                controls=ctrl,
                buffer_count=6,
            )
            cam.configure(config)
            encoder = H264Encoder(bitrate=self.bitrate, repeat=True, iperiod=self.iperiod)
            source = self

            class _Out(Output):
                def outputframe(self, frame, keyframe=True, timestamp=None, packet=None, audio=False):
                    if audio:
                        return
                    if source.stamp == "sensor":
                        # Picamera2 passes µs since its first frame; firsttimestamp is that frame's sensor time (µs,
                        # CLOCK_MONOTONIC). Task 32 Step 6 checks this against the installed picamera2's source.
                        t_ns = source._to_realtime((encoder.firsttimestamp + timestamp) * 1000)
                    else:
                        t_ns = time.time_ns()
                    on_packet(bytes(frame), bool(keyframe), int(t_ns))

            cam.start_recording(encoder, _Out())
        except Exception:
            cam.close()  # free the camera, so the next attempt can open it
            raise
        self._cam = cam
        return {
            "camera": "front", "width": self.width, "height": self.height, "fps": self.fps, "codec": "h264",
            "sensor": "imx708_wide", "exposure_us": self.exposure_us, "gain": self.gain, "stamp": self.stamp,
        }  # fmt: skip

    def stop(self) -> None:
        cam, self._cam = self._cam, None
        if cam is not None:
            cam.stop_recording()
            cam.close()


class FileSource:
    """Plays a video file as if it were the camera: decoded with PyAV, re-encoded to H.264 (libx264, zerolatency,
    no B-frames, SPS/PPS on every I-frame), paced at the file's frame rate, each frame stamped with the realtime it
    was due. Downscaled to at most max_side. For the fake Pi in the box replay (Task 30) and Pi bring-up before the
    camera arrives (Task 32).

    Like a camera, it keeps to real time: a frame decoded more than one frame interval after it was due is skipped
    (not encoded; counted in `skipped`), so a CPU that cannot encode every frame (the Pi's, at 540x960) sends fewer
    frames instead of falling further and further behind until the client drops them all as too old. If skipping
    would leave more than max_gap_s without a frame (decoding alone slower than real time: a Pi throttled by
    under-voltage), the late frame is sent, stamped now, and the schedule starts again from it (counted in
    `restarts`): the video plays slower for a while, but the link never goes quiet."""

    def __init__(
        self,
        path: str | Path,
        fps: float | None = None,
        iperiod: int = 15,
        loop: bool = True,
        max_side: int = 1920,
        bitrate: int = 8_000_000,
        max_gap_s: float = 0.2,
        clock_ns: Callable[[], int] = time.time_ns,
    ) -> None:
        self.path, self.fps, self.iperiod, self.loop = Path(path), fps, iperiod, loop
        self.max_side, self.bitrate, self.max_gap_s, self._clock_ns = max_side, bitrate, max_gap_s, clock_ns
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.skipped = 0
        self.restarts = 0

    def start(self, on_packet: OnPacket) -> dict:
        import av

        with av.open(str(self.path)) as container:
            stream = container.streams.video[0]
            w, h = stream.codec_context.width, stream.codec_context.height
            fps = self.fps or float(stream.average_rate or 30)
        scale = min(1.0, self.max_side / max(w, h))
        self._size = (2 * round(w * scale / 2), 2 * round(h * scale / 2))
        self._rate = fps
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, args=(on_packet,), daemon=True)
        self._thread.start()
        return {
            "camera": "front", "width": self._size[0], "height": self._size[1], "fps": fps, "codec": "h264",
            "source": f"file:{self.path.name}",
        }  # fmt: skip

    def _encoder(self):
        import av

        codec = av.CodecContext.create("libx264", "w")
        codec.width, codec.height = self._size
        codec.pix_fmt = "yuv420p"
        codec.time_base = Fraction(1, round(self._rate))
        codec.bit_rate = self.bitrate
        codec.options = {
            "preset": "ultrafast",
            "tune": "zerolatency",
            "x264-params": f"keyint={self.iperiod}:min-keyint={self.iperiod}:scenecut=0:bframes=0:repeat-headers=1",
        }
        return codec

    def _run(self, on_packet: OnPacket) -> None:
        import av

        encoder = self._encoder()
        t0, n, last_sent = self._clock_ns(), 0, None
        max_gap_ns = round(self.max_gap_s * 1e9)
        while not self._stop.is_set():
            with av.open(str(self.path)) as container:
                for frame in container.decode(video=0):
                    due = t0 + round(n * 1e9 / self._rate)
                    now = self._clock_ns()
                    wait = (due - now) / 1e9
                    if self._stop.wait(wait if wait > 0 else 0):
                        return
                    if wait < -1 / self._rate:  # more than a frame late
                        if last_sent is not None and now - last_sent < max_gap_ns:
                            self.skipped += 1  # skip it, as a camera would drop it
                            n += 1
                            continue
                        t0, due = t0 + now - due, now  # skipping cannot catch up: send it, start again from now
                        self.restarts += 1
                    last_sent = max(due, now)
                    out = frame.reformat(width=self._size[0], height=self._size[1], format="yuv420p")
                    out.pict_type = av.video.frame.PictureType.NONE  # else the decoded I/P type is copied over
                    out.pts = n
                    for packet in encoder.encode(out):
                        on_packet(bytes(packet), packet.is_keyframe, due)
                    n += 1
            if not self.loop:
                return

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(2.0)
