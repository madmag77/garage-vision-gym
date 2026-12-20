"""vision-live: camera processes, the command queue and the main loop."""

from __future__ import annotations

import logging
import multiprocessing as mp
import queue
import threading
import time
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

from gymvision.live.clips import ClipDone, validate_clip_command
from gymvision.live.coordinator import MODES, Coordinator
from gymvision.live.worker import CameraConfig, CameraHealth, PoseConfig, ReplayStart, camera_process_main

log = logging.getLogger(__name__)


class LiveApp:
    """One process per camera (spawned, so CUDA initialises cleanly in each) sending PoseFrame / Preview /
    CameraHealth items over one queue to the coordinator in this process. Commands (from the control server's
    thread) go through a queue and are applied by the main loop, so the coordinator stays single-threaded. The control
    thread's reads (state(), preview()) take a lock the loop holds while it changes the coordinator or the processes.

    prefetch runs once before any worker starts (the model download race, Decision 17). exit_at_end: stop when the
    side camera's process has ended (a replayed or simulated session) and its items are counted.

    Stopping ("off", or the end of run) keeps taking items off the queue while the processes exit: a process blocked
    on a full queue, or with items still in its queue's feeder thread, cannot exit otherwise. Of those late items,
    clip results (ClipDone) and camera health still reach the coordinator (the last set's clips are finished then);
    poses and previews are thrown away, and every start gets a fresh queue, so nothing from a stopped (or
    terminated) process reaches the next session. A command that arrives as run() stops is still applied (its mode
    event is sent; no camera restarts).

    Each camera process also gets its own command queue: record_start / record_stop go to every camera, and come
    back as ClipDone items. prepare (optional) rewrites the cameras at each start, before the replay barrier is built
    from them.

    Every liveness_s the loop checks the camera processes: one that died (a crash, the OOM killer) breaks the replay
    start barrier, so the other camera does not wait for it, and is reported as an "error" camera unless it said so
    itself. The next start (a mode command other than "off") replaces all the processes.

    An item the coordinator fails on (or a tick that fails) is logged and dropped: one odd frame does not end
    vision-live.

    A camera with record_dir records each start into a new <UTC timestamp>-<n> subdirectory of it (n counts the
    starts), so a session after "off" never collides with the last one's files."""

    def __init__(
        self,
        cameras: list[CameraConfig],
        pose: PoseConfig,
        coordinator: Coordinator,
        worker_target: Callable = camera_process_main,
        prefetch: Callable[[], None] | None = None,
        exit_at_end: bool = False,
        prepare: Callable[[list[CameraConfig]], list[CameraConfig]] | None = None,
        liveness_s: float = 1.0,
    ) -> None:
        self.cameras, self.pose, self.coordinator = cameras, pose, coordinator
        self.worker_target, self.prefetch, self.exit_at_end = worker_target, prefetch, exit_at_end
        self.liveness_s = liveness_s
        self.prepare = prepare  # rewrites the cameras at each start (the simulator's start time)
        self._ctx = mp.get_context("spawn")
        self._items = self._new_queue()
        self._commands: queue.Queue[dict] = queue.Queue()
        self._procs: dict[str, mp.Process] = {}
        self._lock = threading.RLock()  # the coordinator and _procs, against the control thread's reads
        self._stops: dict[str, object] = {}
        self._cmd_queues: dict[str, object] = {}  # each camera process's clip commands
        self._replay_start: ReplayStart | None = None
        self._prefetched = False
        self._starts = 0
        self._dead: set[str] = set()  # camera processes seen dead since this start
        self._next_liveness = 0.0

    # called from other threads -------------------------------------------------------------------------------

    def submit(self, command: dict) -> None:
        """Validate and queue a control command; raises ValueError for a bad one (of any type: it comes from JSON)."""
        if "mode" in command and "command" in command:
            raise ValueError('give "mode" or "command", not both')
        if "mode" in command:
            mode, exercise = command["mode"], command.get("exercise")
            if not isinstance(mode, str) or mode not in MODES:
                raise ValueError(f"unknown mode {mode!r}; expected one of {', '.join(MODES)}")
            if mode == "active" and (not isinstance(exercise, str) or exercise not in self.coordinator.exercises):
                raise ValueError(f"unknown exercise {exercise!r}")
        elif command.get("command") in ("record_start", "record_stop"):
            validate_clip_command(command)
        elif command.get("command") != "reset_set":
            raise ValueError('expected {"mode": ...}, {"command": "reset_set"}, or a record_start / record_stop')
        self._commands.put(dict(command))

    def state(self) -> dict:
        with self._lock:
            state, procs = self.coordinator.state(), dict(self._procs)
        return {**state, "workers": {n: p.is_alive() for n, p in procs.items()}}

    def preview(self, camera: str) -> bytes | None:
        with self._lock:
            item = self.coordinator.previews.get(camera)
        return item.jpeg if item is not None else None

    # main loop -----------------------------------------------------------------------------------------------

    def _new_queue(self):
        return self._ctx.Queue(maxsize=300)

    def _start_workers(self) -> None:
        if self._procs:
            if all(p.is_alive() for p in self._procs.values()):
                return
            self._stop_workers()  # a camera process has ended: start them all again (replays together)
        if self.prefetch is not None and not self._prefetched:
            self.prefetch()
            self._prefetched = True
        self._items.close()
        self._items = self._new_queue()  # a terminated process may have left the old one half-written
        cameras = self.prepare(self.cameras) if self.prepare is not None else self.cameras
        # replays (CameraConfig.replay_from) start together once every camera's models are warm: a fresh barrier
        # per start, built from the cameras this start runs (after prepare), so a session after "off" replays from
        # its beginning again
        synced = [cam for cam in cameras if cam.replay_from is not None]
        start = ReplayStart(self._ctx.Barrier(len(synced)), self._ctx.Value("d", 0.0)) if synced else None
        self._replay_start = start
        self._starts += 1
        session = f"{datetime.now(UTC):%Y%m%dT%H%M%SZ}-{self._starts}"
        for cam in cameras:
            if start is not None and cam.replay_from is not None:
                cam = replace(cam, replay_start=start)
            if cam.record_dir:
                cam = replace(cam, record_dir=str(Path(cam.record_dir) / session))
            stop, commands = self._ctx.Event(), self._ctx.Queue()
            proc = self._ctx.Process(
                target=self.worker_target, args=(cam, self.pose, self._items, stop, commands), name=f"gym-{cam.name}",
                daemon=True,
            )  # fmt: skip
            proc.start()
            with self._lock:
                self._procs[cam.name], self._stops[cam.name], self._cmd_queues[cam.name] = proc, stop, commands

    def _stop_workers(self, timeout: float = 15.0) -> None:
        """Stop every camera process; one still running after `timeout` is terminated. Generous: a process stops its
        capture thread (up to 5 s for a source's last read), finishes its last clip and closes its recorder. The item
        queue keeps moving meanwhile, so each process can flush and exit."""
        if self._replay_start is not None:
            self._replay_start.abort()  # a process still waiting for the others to start its replay
            self._replay_start = None
        for stop in self._stops.values():
            stop.set()
        deadline = time.monotonic() + timeout
        while any(p.is_alive() for p in self._procs.values()) and time.monotonic() < deadline:
            self._drain_stopping(0.05)
        for proc in self._procs.values():
            if proc.is_alive():
                proc.terminate()
            proc.join(timeout=2.0)
        with self._lock:
            self._procs.clear()
            self._stops.clear()
            for commands in self._cmd_queues.values():
                commands.close()  # its process is gone: release the pipe now, not when it is garbage-collected
            self._cmd_queues.clear()
        self._dead.clear()
        self._drain_stopping(0.0)

    def _drain_stopping(self, timeout: float) -> int:
        """Empty the item queue while the processes stop: clip results and camera health go to the coordinator
        (the last set's clips are finished now); poses and previews of the ending session are thrown away."""
        n = 0
        try:
            item = self._items.get(timeout=timeout) if timeout > 0 else self._items.get_nowait()
            while True:
                if isinstance(item, ClipDone | CameraHealth):
                    self._handle(item)
                n += 1
                item = self._items.get_nowait()
        except (queue.Empty, OSError, ValueError):  # empty, or closed (_handle never raises)
            return n

    def _handle(self, item) -> None:
        """One item to the coordinator, under the lock; an item it fails on is logged and dropped."""
        try:
            with self._lock:
                self.coordinator.handle(item)
        except Exception:
            log.exception("dropped a %s the coordinator failed on", type(item).__name__)

    def _check_workers(self) -> None:
        """A camera process that has died: break the replay start barrier, and report it unless it already did (an
        exception in run_camera sends an "error" CameraHealth; a hard crash sends nothing)."""
        dead = [(name, p) for name, p in self._procs.items() if name not in self._dead and not p.is_alive()]
        if not dead:
            return
        if self._replay_start is not None:
            self._replay_start.abort()
        self._drain(0.0)  # what it sent before it died
        for name, proc in dead:
            self._dead.add(name)
            last = getattr(self.coordinator, "health", {}).get(name)
            if proc.exitcode != 0 and (last is None or last.status != "error"):
                message = f"camera process exited unexpectedly (exit code {proc.exitcode})"
                with self._lock:
                    self.coordinator.handle(CameraHealth(name, time.time(), "error", message=message))

    def _apply(self, command: dict, start: bool = True) -> None:
        name = command.get("command")
        if name == "reset_set":
            with self._lock:
                self.coordinator.reset_set()
            return
        if name in ("record_start", "record_stop"):
            if not self._procs:
                if name == "record_start":
                    for cam in self.cameras:
                        self._handle(ClipDone(cam.name, command["clip"], "error", message="cameras are off"))
                return
            for commands in self._cmd_queues.values():
                commands.put(command)
            return
        mode = command["mode"]
        if mode == "off":
            self._stop_workers()
        elif start:
            self._start_workers()
        with self._lock:
            self.coordinator.set_mode(mode, command.get("exercise"))

    def _apply_commands(self, start: bool = True) -> None:
        while True:
            try:
                command = self._commands.get_nowait()
            except queue.Empty:
                return
            self._apply(command, start)

    def _drain(self, timeout: float) -> int:
        n = 0
        try:
            item = self._items.get(timeout=timeout) if timeout > 0 else self._items.get_nowait()
            while True:
                self._handle(item)
                n += 1
                item = self._items.get_nowait()
        except queue.Empty:
            return n

    def _tick(self, now: float | None = None) -> None:
        try:
            with self._lock:
                self.coordinator.tick(now)
        except Exception:
            log.exception("the coordinator's tick failed")

    def _ended(self) -> bool:
        side = self._procs.get("side")
        return side is not None and not side.is_alive()

    def run(self, stop: threading.Event | None = None) -> None:
        stop = stop or threading.Event()
        try:
            while not stop.is_set():
                self._apply_commands()
                self._drain(0.02)
                self._tick()
                if time.monotonic() >= self._next_liveness:
                    self._next_liveness = time.monotonic() + self.liveness_s
                    self._check_workers()
                if self.exit_at_end and self._ended():
                    for worker_stop in self._stops.values():
                        worker_stop.set()  # a live camera (the Pi's front stream) never ends by itself
                    deadline = time.monotonic() + 5.0
                    while self._drain(0.2) and time.monotonic() < deadline:
                        self._tick()
                    self._tick(self.coordinator._clock() + 1.0)
                    break
        finally:
            self._apply_commands(start=False)  # a command that came in as we stopped still gets its event
            self._stop_workers()
