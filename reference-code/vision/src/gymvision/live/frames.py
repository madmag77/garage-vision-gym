"""Frames between capture, pose and the coordinator, and the latest-frame-wins mailbox."""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterable
from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True, eq=False)
class Frame:
    t: float  # capture time, seconds since the epoch on the server's (chrony-synced) clock
    image: np.ndarray  # BGR, upright
    seq: int


@dataclass(frozen=True, eq=False)
class PoseFrame:
    """One camera frame after pose: what a camera process sends to the coordinator."""

    camera: str
    seq: int
    t: float  # capture time
    t_pose_done: float  # server time when pose and tracking finished
    kps: np.ndarray | None  # (26, 3) [x, y, conf] of the main person in the upright frame, or None
    width: int
    height: int
    det_ran: bool
    det_every: int
    dropped: int  # frames latest-frame-wins dropped before this one


class LatestFrame:
    """A one-frame mailbox. put() replaces a frame nobody took yet (counted as dropped), so a slow reader always
    gets the newest frame and never a backlog."""

    def __init__(self) -> None:
        self._cond = threading.Condition()
        self._frame: Frame | None = None
        self._closed = False
        self._dropped = 0

    def put(self, frame: Frame) -> None:
        with self._cond:
            if self._closed:
                return
            if self._frame is not None:
                self._dropped += 1
            self._frame = frame
            self._cond.notify()

    def get(self, timeout: float | None = None) -> Frame | None:
        """The newest frame, waiting up to `timeout`; None on timeout or once closed and empty."""
        with self._cond:
            self._cond.wait_for(lambda: self._frame is not None or self._closed, timeout)
            frame, self._frame = self._frame, None
            return frame

    def take_dropped(self) -> int:
        with self._cond:
            n, self._dropped = self._dropped, 0
            return n

    def close(self) -> None:
        with self._cond:
            self._closed = True
            self._cond.notify_all()

    @property
    def closed(self) -> bool:
        with self._cond:
            return self._closed and self._frame is None


class CaptureThread(threading.Thread):
    """Reads a source (any iterable of Frame) as fast as it delivers, into a mailbox and/or a callback. Closes the
    mailbox when the source ends or fails; the failure is kept in `error`."""

    def __init__(
        self,
        source: Iterable[Frame],
        mailbox: LatestFrame | None = None,
        on_frame: Callable[[Frame], None] | None = None,
        name: str = "capture",
    ) -> None:
        super().__init__(name=name, daemon=True)
        self.source, self.mailbox, self.on_frame = source, mailbox, on_frame
        self.error: BaseException | None = None
        self.frames = 0

    def run(self) -> None:
        try:
            for frame in self.source:
                self.frames += 1
                if self.on_frame is not None:
                    self.on_frame(frame)
                if self.mailbox is not None:
                    self.mailbox.put(frame)
        except Exception as exc:  # reported by the owner (camera health), not raised in a thread
            self.error = exc
        finally:
            if self.mailbox is not None:
                self.mailbox.close()

    def stop(self) -> None:
        close = getattr(self.source, "close", None)
        if close is not None:
            close()
