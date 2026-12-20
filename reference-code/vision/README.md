# gymvision

Pose-based rep counting for the garage gym (milestone M1). Design: `../docs/superpowers/specs/2026-11-16-gym-app-design.md`.

## On the Mac (no GPU needed)

```bash
uv sync
uv run pytest -q                                   # unit tests + golden set
uv run ruff check .
uv run gymvision count golden/fixtures/squat-01.json.gz --exercise squat
uv run gymvision golden                            # golden-set table and targets
```

## On the GPU box (`ssh box`)

`box` is an ssh alias for the GPU server (a `Host box` entry with its address and your user in `~/.ssh/config`):
use your own alias or `user@address` in the commands below.

Pose extraction runs in the `gymvision:m2` Docker image (CUDA 13.0, cuDNN 9, onnxruntime-gpu). The `gpu` extra in
`pyproject.toml` pins rtmlib and onnxruntime-gpu; it is never installed on the Mac or in CI.

Sync the code and build. The dependency layer is cached, so a code-only change rebuilds in seconds:

```bash
rsync -a --delete --exclude .venv --exclude __pycache__ --exclude .pytest_cache --exclude .ruff_cache \
  vision/ box:~/gym-app/vision/
ssh box 'cd ~/gym-app/vision && docker build -t gymvision:m2 .'
```

Run containers as your own user, with data and the model cache on the HDD under `/data/gym-app`:

```bash
ssh box 'docker run --rm --gpus all --user "$(id -u):$(id -g)" -e HOME=/tmp \
  -e XDG_CACHE_HOME=/data/gym-app/cache -v /data/gym-app:/data/gym-app \
  gymvision:m2 extract /data/gym-app/golden-videos/squat-01.mov -o /data/gym-app/fixtures/squat-01.json.gz'
```

`extract` options: `--mode` (default `balanced`), `--device` (default `cuda`), `--rotate`, and `--det-every N`
(default 1). With `--det-every N` the person detector runs only every N frames; in between, each person's box comes
from their keypoints on the previous frame. If tracking loses the person, the detector runs again on the next frame;
if the detector finds nobody, it waits for its next scheduled frame, so a person entering an empty scene is picked
up within N-1 frames. The fixture records the settings in a top-level `"meta"` object
(`{"mode": "balanced", "det_every": 3}`). Fixtures without it load as before. See Known limitations before using
N > 1.

Commands that don't run pose (`count`, `overlay`) don't need `--gpus all`:

```bash
ssh box 'docker run --rm --user "$(id -u):$(id -g)" -e HOME=/tmp \
  -e XDG_CACHE_HOME=/data/gym-app/cache -v /data/gym-app:/data/gym-app \
  gymvision:m2 overlay /data/gym-app/golden-videos/squat-01.mov /data/gym-app/fixtures/squat-01.json.gz \
  --exercise squat -o /data/gym-app/overlays/squat-01.mp4'
```

Data layout on the box:

- `/data/gym-app/golden-videos/`: recordings (never committed)
- `/data/gym-app/fixtures/`: extracted keypoints (`.json.gz`)
- `/data/gym-app/overlays/`: skeleton videos for checking by eye
- `/data/gym-app/cache/rtmlib/`: RTMPose/YOLOX models. rtmlib downloads them on first use into
  `$XDG_CACHE_HOME/rtmlib`; this is a plain directory on the HDD, not a Docker volume.

Docker's storage on the box is a shared, nearly full NVMe. Rebuild only when needed, and remove dangling images
your rebuilds leave behind (`docker rmi <id>`, never a global prune).

Golden-set workflow: `golden/README.md`.

## Benchmark gate (GPU box)

`gymvision bench` checks that pose keeps up with live cameras: N streams, one process each, decoding and running
pose at real-time pace. The gate is 2 streams of 1080p30.

**Make the clip** once, from a golden video. The short side becomes 1080 pixels, as for a portrait camera:

```bash
ssh box "ffmpeg -y -i /data/gym-app/golden-videos/squat-01.mov \
  -vf \"scale='if(gt(iw,ih),-2,1080)':'if(gt(iw,ih),1080,-2)',fps=30\" -c:v libx264 -crf 18 -an \
  /data/gym-app/bench-1080p30.mp4"
```

**Run 2 streams** (run it twice and use the second result: the first may download models into the cache):

```bash
ssh box 'docker run --rm --gpus all --user "$(id -u):$(id -g)" -e HOME=/tmp \
  -e XDG_CACHE_HOME=/data/gym-app/cache -v /data/gym-app:/data/gym-app \
  gymvision:m2 bench /data/gym-app/bench-1080p30.mp4 --streams 2 --seconds 60'
```

**Reading the output:**

- The first line describes the input: source size and fps, what the streams actually process, the pose mode, and
  how often the person detector runs (`detector every frame`, or `every N frames` with `--det-every N`).
- One line per stream: fps against the target, p50/p95 latency, late frames, the active ONNX Runtime providers, and
  `OK` or `MISS`. A stream is `OK` at >= 98% of the target fps with p95 <= 100 ms.
- The providers (`det=CUDA,CPU pose=CUDA,CPU`) must list CUDA first for both models. With `--device cuda` a
  silent fallback to the CPU is an error (exit 2), not a slow `MISS`.
- `VRAM:` GPU memory before the run, the peak, and the increase, against the 3072 MiB budget. It covers the whole
  GPU, so other jobs' memory changes show up too. Going over the budget prints a warning but does not change the
  exit code. The line is missing when `nvidia-smi` is not available in the container.
- Exit code: `0` every stream `OK`, `1` the bench ran but a stream missed the target, `2` an error (a stream
  crashed, no CUDA, rtmlib missing, a bad video).

**Options:**

- `--mode lightweight`: the smaller RTMPose models, cheaper than `balanced`, but it miscounts 2 of the 8 golden sets
  (deadlift-03 and deadlift-05; see the benchmark results below).
- `--det-every N` (default 1): run the person detector only every N frames, and take the boxes from the previous
  frame's keypoints in between, like rtmlib's `PoseTracker`. YOLOX detection is 15.3 of the 20.5 ms that `balanced`
  detection + pose take per 1080p frame, so this keeps the `balanced` models while cutting most of the detector
  cost. The same flag on `extract` gives fixtures to check its accuracy against the golden set.
- `--no-realtime`: feed frames as fast as possible instead of at 30 fps, to see the ceiling. Use it to read the
  headroom, not as the gate.
- Also: `--streams N`, `--seconds S`, `--fps F` (feed rate and target), `--rotate`, `--max-side` (default 1920).

**Shared GPU:** the 3090 Ti also trains models. A run during training competes for the GPU, so its results are the
worst case; note in the results whether training was running.

**VRAM cap:** every process that runs the pose models caps ONNX Runtime's CUDA memory arena at
`GYM_VISION_GPU_MEM_GB` (default 1; half for the detector's session, half for the pose model's; `0` = no cap), so a
leak or a burst cannot eat the GPU training uses. rtmlib has no provider options: `RtmlibEstimator` puts
`gpu_mem_limit` into rtmlib's provider setting while it builds the sessions (`pose.py`). The cap covers the arena,
not the CUDA context or cuDNN's workspace; the balanced models measured about 0.7 GB per process in all (a 1 GB cap
changed nothing). `gymvision live` runs one such process per camera, so its total is the cap times the number of
cameras: 2 GB for two by default, plus each process's CUDA context.

**Results:** `docs/benchmarks/2026-11-m1-python-throughput.md`.

## Live counting (M2)

`gymvision live` is vision-live (spec §3): one process per camera (capture -> pose -> main person), a coordinator
that pairs the two cameras' frames, triangulates them with the active calibration and counts reps, and an HTTP
server on :8091 (`POST /control`, `GET /health`, `GET /preview/side.jpg`, `GET /preview/front.jpg`). Events go to
core's `POST /internal/vision/events`; until M3, `gymvision events` is a stand-in that prints them.

```bash
# on the box (Docker: --network host, plus --device /dev/videoN for the webcam)
gymvision events --port 8090 --log /data/gym-app/runs/events.jsonl &
gymvision live --side v4l2:/dev/video0 --front listen:5800 --exercise squat \
  --events http://127.0.0.1:8090/internal/vision/events
gymvision latency /data/gym-app/runs/events.jsonl
gymvision live --simulate --exercise squat     # the virtual garage: no cameras, no GPU
```

**Events** (vision -> core, `POST /internal/vision/events`, one JSON object per request; core answers 2xx, and 4xx
means "bad event, don't resend"; times are Unix seconds on the box's clock):

| `type` | Fields |
|---|---|
| `rep` | `t` (capture time of the frame that completed the rep), `exercise`, `set`, `count` (full reps in the set), `count_by_side` (`{"left": n, "right": m}` for one-arm exercises, else null), `partial`, `partial_count`, `side`, `source` (`3d`/`2d`), `t_start`, `t_far` (time of the extreme farthest from the rest position: squat: bottom, deadlift: lockout, curl/press: top), `t_end`, `extreme`, `metrics` (the exercise's form checks, `checks` in `exercises.yaml`, by name: each the value measured on the side camera's keypoints around the rep, or null when it could not be measured, e.g. `{"lean_back": 12.0, "lockout": 158.0}`; `{}` for an exercise without checks. The measuring words are in `gymvision/checks.py` and `measures.py`, described in `docs/superpowers/specs/2026-11-24-form-checks-dsl-design.md`. Core judges the values against each check's aim or the exercise's coaching targets. A rep with a check at a moment after it is counted is sent once that moment has passed: the lockout (`rest_peak`: the overhead press), at most 1 s after `t`; the bar back on the floor (`bar_on_floor`: the deadlift), at most 3 s after `t`; if the side camera stalls meanwhile, the main loop's tick sends it 0.5 s after that. `latency_ms` includes that wait), `emitted_at`, `latency_ms` (emitted_at - t) |
| `rep_rejected` | `t`, `exercise`, `set`, `t_start`, `code` (stable: `started_far` \| `too_short` \| `too_long` \| `return_not_seen` \| `short_phase` \| `bar_drift` \| `outside_image` \| `posture`: dumbbell rows only count bent over, so arm movements while standing are rejected; an overhead press only counts with an arm straightened as the wrists reach the top (`min_top_elbow_angle`), so someone walking up to the camera is rejected; a squat only counts with the hands up at the bar (`min_wrist_height`), so picking a plate up off the floor is rejected; a bench press only counts lying down (`min_torso_tilt`), so sitting up after racking the bar is rejected \| `frame_edge`: the torso was at the left or right edge of the side camera's image, someone walking past rather than lifting \| `too_close`: the torso was longer than `max_torso_size` (0.35) of the side camera's image height, someone standing right at the camera; core shows no notice for `posture`, `frame_edge` or `too_close`), `reason` (free text for people; may change), `side`, `emitted_at` |
| `set_idle` | `t`, `exercise`, `set` (the set that ended), `reason` (`no_rep` \| `person_absent` \| `command`), `count`, `count_by_side`, `partial_count`, `emitted_at` |
| `camera` | `t`, `camera`, `status` (`starting` \| `ok` \| `no_frames` \| `error` \| `stopped`), `fps`, `dropped`, `det_every`, `age_p50_ms`, `age_p95_ms`, `message`, `source` (link stats) |
| `mode` | `t`, `mode` (`off` \| `watching` \| `active`), `exercise` |
| `recording` | `t`, `clip`, `camera`, `status` (`saved` \| `discarded` \| `empty` \| `error`), `file` (relative to `--clips`), `t_start`, `t_end`, `frames`, `message`, `part` (1, or 2, 3, ... for the rest of a clip after a vision restart; optional, default 1) (M3, see below) |

- **Set numbers restart at 1 on every mode change** (every `mode` event, even `active` with the same exercise again)
  and go up by one when a set with reps ends. `set` is vision's own number, not core's set id: read it together
  with the latest `mode` event.
- **`set_idle` is advisory.** It says vision's counter reset after a set with reps (8 s without a rep, or the
  exercise's `set_gap_seconds`: 15 s for deadlifts, but 8 s again once the lifter has been out of the rest
  position longer than any rep, i.e. stood up from the bar; nobody in view for 3 s; or a command: a mode change or
  `reset_set`). Core owns the set state (spec §5) and decides what it means.
- **`rep_rejected.code` is the contract; `reason` is not.** A one-arm exercise's mirrored movement (the other arm seen
  through this arm's keypoints) is ignored without an event, and a partial rep is a `rep` with `partial: true`.
- vision drops an event core rejects with a 4xx and does not resend it, except a 401/403 (a token mismatch): that is
  logged as an error on every occurrence and retried with backoff, so the events wait for a fixed token;
  `events.auth_failing` in `GET /health` says so.
- vision resends an event core answers 503 (nothing was tried: the database is offline, or core can't save until
  it reads the workout back), 502 or 504, or does not answer, for as long as that lasts. A 500 (core is up and
  consistent, but the database refused this event's own save) is retried 5 times with the same backoff, then dropped
  with one error naming the event and core's reason (`events.refused` in `GET /health` counts them), so one event the
  database always refuses does not hold up every event behind it. A `mode` event is never dropped, not even after
  500s (core would keep the old set number and counts): it is retried for as long as it takes, with an error logged
  once the backoff reaches its maximum.
- What holds the queue up is in `GET /health` too: `events.head_blocked_s` is how long the event at the head has
  been failing (null while it is not), `events.head_type` its type and `events.head_status` core's last answer to it
  (null: no answer). Core shows a warning when it passes 30 s. When more than 1000 events wait, the oldest are
  dropped (`events.dropped` counts them; core warns about those too). `boot_id` (a random id made when vision
  starts) tells core that vision restarted, so the new process's counts are all new to it.

Core (or you, until M3) switches modes with `POST /control` (spec §9; `--control-port`, default 8091, on
`--control-host`, default `127.0.0.1`). A command that is not one of these is refused with a 400:

```bash
curl -X POST localhost:8091/control -d '{"mode": "active", "exercise": "deadlift"}'  # count this exercise
curl -X POST localhost:8091/control -d '{"command": "reset_set"}'                       # end the set now
curl -X POST localhost:8091/control -d '{"mode": "watching"}'                           # previews, no counting
curl -X POST localhost:8091/control -d '{"mode": "off"}'                                # both cameras off
```

**A webcam** (`--side v4l2:DEV`, `--front v4l2:DEV`) is read as MJPEG at `--side-size` / `--front-size` (default
`1920x1080`, before `--side-rotate` / `--front-rotate`) and 30 fps. The size must be one the camera has in MJPEG (`v4l2-ctl -d DEV --list-formats-ext`): V4L2
silently falls back to the nearest size it has (the C310, a 720p webcam, gives 1280x960 when asked for 1080p), so
vision refuses any other size or format and says what it got (the camera's `message` in `GET /health`, retried every
second). `gymvision record` and `gymvision calibrate check` take the sizes too. For a steady 30 fps set manual
exposure with `--side-controls` / `--front-controls`, e.g. `auto_exposure=1,exposure_dynamic_framerate=0` (plus `exposure_time_absolute=N`
to taste): auto exposure drops to 10-20 fps in dim light. Mode controls (`auto_*`, `*_auto`, `*_automatic*`) are set
first in a v4l2-ctl call of their own, then all the controls: a camera may drop a write to a control its auto mode
still holds inactive. Frames are decoded by FFmpeg (PyAV), not libjpeg, which prints a "Corrupt
JPEG data" line per frame for some webcams; a frame that fails to decode is skipped (`decode_errors` in the camera's
`source` stats) and a second of them in a row reopens the camera.

A calibration is only used for frames of the size it was made at (each camera's intrinsics keep `image_size`, upright).
When a camera's frames are another size (another webcam, a changed `--side-size`), vision prints a warning naming the
camera and both sizes, adds it to that camera's `message` (in `GET /health` and its `camera` events), and turns 3D
counting off (reps are counted from the side view) until it is recalibrated at the new size.

With a Pi as the front camera, it connects to `--front listen:5800` by itself (see `pi/README.md`). The active calibration's
`time_offset_s.front` (from `calibrate timesync`) is added to the front camera's frame times before they are paired
with the side camera's. A side frame waits up to 160 ms (`--pair-wait-ms`) for its front partner, because the Pi's frames arrive about 85 ms after capture. Without an active calibration, or for `side_only` exercises, counting uses the side view
only. `--record [DIR]` keeps the raw streams for replay: each start (each change from `off`) records into a new
`DIR/<UTC timestamp>-<n>/` (`--side rec:DIR/...-1:side --front rec:DIR/...-1:front`). DIR must be absolute and outside a
git work tree (`--force` to override); without it, a new timestamped directory under `$GYM_RECORDINGS`
(`/data/gym-app/recordings`) is the DIR, as for `gymvision record`.

Calibration (`gymvision board`, `gymvision calibrate ...`): see `docs/superpowers/plans/2026-11-17-m2-live-capture.md`
Task 34 for the session. A board too big for one sheet is printed across several A4 sheets with `--tile`: for the
600 mm box, `gymvision board --tile --squares 6x6 --square-mm 85 -o board.pdf` writes 6 sheets (cut marks on the inner
edges) and `calibrate` then takes `--squares 6x6 --square-mm <the measured width / 6>`.

### With core (M3)

Core drives vision-live: `POST /control` with `{"mode": "off" | "watching" | "active", "exercise": "<slug>"}`,
`{"command": "reset_set"}`, `{"command": "record_start", "clip": "<session>/<set>", "t_from": <unix s>}` and
`{"command": "record_stop", "clip": ..., "t_to": <unix s>, "discard": false}`. The control server listens on
`127.0.0.1` (`--control-host` to change it): nothing on the LAN can switch the cameras on. Events carry
`Authorization: Bearer $GYM_API_TOKEN` (`--token-env` names another variable).

With `--clips /data/gym-app/recordings` (`--clips` alone: `$GYM_RECORDINGS`, default `/data/gym-app/recordings`;
like `--record`, an absolute path outside any git work tree unless `--force`) each camera keeps its last 20 s of H.264 and writes a set's clip from 5 s
before its first rep to 2 s after its last into `<clips>/<session>/<set>/<camera>.h264` (+ `.ts.jsonl`,
`.meta.json`), 45 s behind live, and reports it with a `recording` event. The side webcam is encoded with NVENC
when PyAV's FFmpeg can use it in the container, else libx264 (`--clip-encoder`); the front camera's packets from the
Pi are stored as they came. Read a clip with `iter_recording(dir, camera)` or replay it with `--side rec:DIR:side`.
A `record_start` for the clip a camera is already recording changes nothing (core re-sends it for a set it
restored after a restart); one for another clip ends the open clip there and starts the new one. A vision process
that stops mid-clip saves what it has; when core sends the set's `record_start` again (it does on vision's `mode`
event) the rest goes into the next part, `<camera>-p2.h264` (`-p3`, ...: recordings are never overwritten), reported
with `part: 2`. A `record_stop` with `discard` deletes every part of the camera's clip. With less than
`--clips-min-free-gb` (2) free on the clips disk a `record_start` is refused with an `error` recording event saying
so; a write that fails (a full disk) ends that clip with one `error` event, and the camera goes on.

```bash
gymvision live --mode off --side v4l2:/dev/video0 --front listen:5800 --clips /data/gym-app/recordings \
  --events http://127.0.0.1:8090/internal/vision/events
gymvision live --simulate --sim-loop --mode off --events http://127.0.0.1:8090/internal/vision/events  # no cameras
```

## Adding a new exercise

A new exercise is recorded from both cameras first, and its counter is tuned from that recording. This is a script,
not part of the app.

1. **Record**, with no workout open, from the Mac: `GYM_BOX=<ssh host> tools/record-exercise record chest_fly 120`
   (on the box: `deploy/record-exercise.sh record chest_fly 120`). It pauses the vision service, records both cameras
   with `gymvision record` in a one-off container of the same compose service (same webcam settings), and always
   starts vision again, also after Ctrl-C or a dropped ssh session. Timing starts once both cameras deliver (the Pi
   takes a few seconds to connect), after a 5 s countdown. Do a few sets in the spot. It saves
   `/data/gym-app/recordings/lab/<name>-<UTC time>/`.
2. **Report**: `tools/record-exercise report /data/gym-app/recordings/lab/<name>-<time>` runs
   `gymvision lab-report`: pose on each camera (kept as `<camera>.keypoints.json.gz` in the recording, so a second
   report is instant), then each signal's range and turning points per body side, which signal moves most, and
   suggested `rest_side` / `rest_threshold` / `far_threshold` / `full_rom_threshold` from the side camera.
3. **Add it** to `src/gymvision/exercises.yaml` with those thresholds, and to `EXPECTED` in `tests/test_exercises.py`.
   The app lists exercises from a Swift enum: add the case and its spoken name to `ios/Spotter/Exercise.swift`, what
   Siri hears to `ios/Spotter/ExerciseAppEnum.swift`, and bump the count in `ios/SpotterTests/ExerciseTests.swift`.
4. **Check** the counter on the recording: `gymvision live --mode active --exercise <slug> --side rec:<dir>:side
   --front rec:<dir>:front --events - --control-port 0` (add `--calibration-dir /data/gym-app/calibration` for 3D),
   then deploy vision and core (core reads the catalogue at build time) and install the app.

## Known limitations / M2

M1 counts reps offline, one recording at a time. Before counting live, or trusting new exercises and camera setups:

- **Counter state is per stream, with no set reset.** `RepCounter` keeps its state for as long as it is fed. Offline
  that is one recording; a live stream runs across several sets and has no set boundary yet.
- **The first rep from far is handled once per stream.** `count_first_from_far` (a press from the rack) only applies
  in the counter's initial state. In a live stream set 2's first press goes through the normal rest path, its window
  spans the rest between sets, and `max_rep_seconds` can reject it. See the `RepCounter` docstring. No golden
  exercise uses `count_first_from_far` yet.
- **The signal's body side is chosen once per sequence** (`compute_signal`), from the whole recording. That needs the
  whole recording; a live counter needs a causal (sticky) choice.
- **The bar-drift side is chosen per rep** (`bar_drift`): the side whose bar joint has the higher median confidence
  over the rep, independent of the side the signal uses. If the far side's joint scores higher for a rep, its noisier
  x is measured.
- **No person tracking.** Each frame takes the person with the largest box of confident keypoints
  (`select_main_person`). Someone walking past closer to the camera takes over for those frames.
- **`--det-every N` tracks between detector frames.** A new person entering the frame, including one entering an
  empty scene, is only picked up on the next detector frame, up to N-1 frames later: when the detector finds nobody
  (or nobody with a usable box), the frames until its next scheduled run return nobody. A bad pose (confident but
  wrong keypoints) steers the next frame's box, and the error can carry on for up to N-1 frames before the detector
  corrects it. Only a tracked frame that loses everyone (no one left with 2 or more keypoints at score >= 0.3)
  forces an early re-detection, on the next frame.
- **Timestamps are frame index / fps**, not the container's presentation timestamps. A variable-frame-rate recording
  (phones) or dropped frames stretch or shrink time, and every duration rule with it.
- **Several rules have no real-recording evidence yet.** They were tuned on synthetic data only and need checking
  when new exercises or camera setups are recorded. The golden set still passes with each of the first three
  disabled, so no real recording depends on them:
  - `min_phase_seconds` (real phases are >= ~0.50 s),
  - `max_rep_seconds`,
  - `max_rest_gap_seconds` (the rest-gap limit),
  - the squat smoothing `beta: 0.05`,
  - the side-coverage rule (`MIN_COVERAGE_RATIO` in `signals.py`),
  - the from-far rise logic (`RISE_WINDOW_SECONDS`, `RISE_BOTTOM_TOLERANCE` in `counter.py`).
- **Only squat and deadlift are tuned on real recordings.** The other five exercises in `exercises.yaml` have
  first-guess values.
