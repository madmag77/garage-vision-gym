# Golden set

Real sets with hand-counted reps, used to prove and tune rep counting (`gymvision golden`, `tests/test_golden.py`).

**Only extracted keypoints are committed.** Videos stay on the GPU box in `/data/gym-app/golden-videos/` and never enter
the repo (privacy, and the project will be open source). `.gitignore` blocks video files.

## Recording

Film from the side: camera level at about hip height, 2.5–3 m away, whole body, bar and plates in frame. Portrait is fine.
Name each file `<exercise>-<nn>.<ext>` with a slug from `src/gymvision/exercises.yaml`, e.g. `squat-03.mov`.
Write down the rep count while lifting or by watching the video afterwards.
The hand count must be FULL reps only: partial reps are reported but never counted.

## Adding a set

The `gymvision:m2` image must be built on the box first: see "On the GPU box" in [`../README.md`](../README.md#on-the-gpu-box-ssh-box).
Run the commands below on the Mac, from the repo root; the `docker run` parts run on the box
through `ssh`.

```bash
# on the Mac, from the repo root (the recording itself stays outside the repo)
scp ~/Downloads/squat-03.mov box:/data/gym-app/golden-videos/
ssh box 'docker run --rm --gpus all --user "$(id -u):$(id -g)" -e HOME=/tmp \
  -e XDG_CACHE_HOME=/data/gym-app/cache -v /data/gym-app:/data/gym-app \
  gymvision:m2 extract /data/gym-app/golden-videos/squat-03.mov -o /data/gym-app/fixtures/squat-03.json.gz'
scp box:/data/gym-app/fixtures/squat-03.json.gz vision/golden/fixtures/
```

If the video is sideways, add `--rotate 90` (or 180/270) to `extract`.
Then add `{fixture: fixtures/squat-03.json.gz, exercise: squat, reps: <hand count>}` to `vision/golden/manifest.yaml`
and run `uv run gymvision golden` from `vision/`.

To check the skeleton and the count by eye, render an overlay on the box and open it with VLC (on the Mac, any
directory):

```bash
ssh box 'docker run --rm --user "$(id -u):$(id -g)" -e HOME=/tmp \
  -e XDG_CACHE_HOME=/data/gym-app/cache -v /data/gym-app:/data/gym-app \
  gymvision:m2 overlay /data/gym-app/golden-videos/squat-03.mov /data/gym-app/fixtures/squat-03.json.gz \
  --exercise squat -o /data/gym-app/overlays/squat-03.mp4'
scp box:/data/gym-app/overlays/squat-03.mp4 ~/Downloads/
```

One-arm sets (both arms in one set: a one-arm row, alternating curls): hand-count each arm and give
`reps_per_side: {left: <n>, right: <n>}` instead of `reps`, plus `arm_order: blocks` (one arm, then the other) or
`arm_order: alternating` (L, R, L, R). They are counted with the live counter, which counts each arm with its own
counter and ignores an arm that only mirrors the other, and pass only as one set with exactly those counts per arm.
Use the arm labels the counter prints (`gymvision count <fixture> --exercise <slug> --live`); with equal counts it
does not matter. A rep whose arm was outside the image is rejected, not counted: the pose model still places joints it
cannot see, e.g. when the lifter walks out of the frame after the set (`dumbbell_row-01` at 59 s).

A side-only phone video sees the far arm only when it is not hidden behind the body. For alternating curls that means
the near arm only: give just that arm (`reps_per_side: {right: 8}`, no `arm_order`); the other arm is printed but not
checked. Both arms of alternating curls are checked on the real cameras with 3D fusion (M2 Task 35).

New phone recordings of other exercises go through the same steps as above (extract on the box with `balanced`,
detector every frame; copy only the `.json.gz`; hand-count full reps); exercises tuned only on synthetic data so far
(`romanian_deadlift`, `bench_press`, `overhead_press`, `curl`) may need their thresholds tuned on the new recording,
re-running the whole golden set after any change.
