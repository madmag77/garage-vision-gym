# Garage Vision Gym

Two ordinary cameras and a little GPU time can make training alone at home more comfortable, and a bit more honest.
The cameras watch you lift. The system counts your reps, measures your form, and shows both on a TV in front of you.
You don't touch a phone between sets.

This repository is a **guide**, not a product. It explains the idea, the setup, how each measurement is calculated,
and what went wrong along the way, so you can build your own version. It comes from one working garage gym, used for
real workouts.

<img src="images/tv.jpg" width="480" alt="The TV on the garage wall after a set of squats: depth 49°, descent 1.1 s, forward lean 27°, a rest timer, and the sets of today and last time. In front of it, a loaded bar on the stands.">

*Between two sets of squats. The first rep wasn't deep enough, so the depth is amber. The small board taped to the wall
is our first front camera, a Raspberry Pi.*

## What it gives you

- **Nothing to remember.** You say "start a workout" and "squats" to a smart speaker. Sets start with your first rep
  and end by themselves when you stop.
- **A live rep count** on the wall, large enough to read with a bar on your back. Half reps are shown separately.
- **Form numbers for every rep**, such as squat depth, judged against a target after the set.
- **Short reminders on the TV** before you lift: the two or three cues that matter for this exercise.
- **A record without typing:** sets, reps, weights, heart rate from a watch, a short video of each set, and your
  progress over time.

Everything runs at home. The video never leaves your network, and the cameras only work during a workout.

## How it works

```
 side camera ──┐                                        ┌── TV: rep count, form, cues
               ├─▶ body joints ─▶ rep counter ─▶ server ─┼── phone: history and progress
 front camera ─┘   (GPU)          and form checks       └── watch: weights, heart rate
                                                 ▲
                              smart speaker: "squats", "set done"
```

1. A pose model finds 26 body points (shoulders, hips, knees, ankles and so on) in each video frame.
2. Simple geometry turns the points into numbers, such as the angle of your knee.
3. A rep is that number going from rest to the far end and back. No AI is needed for this step, only thresholds.
4. The same numbers, taken at the right moment of the rep, tell you about your form.

With both cameras calibrated, the points can be combined into a 3D figure. That helps the counting. The form numbers
on the TV still come from the side camera alone, so **one side camera is a good way to start**.

## The garage

Seen from above. The lifter faces the squat stands.

```
 ═══════════════ wall ═══════[front camera + TV]═══════════════
                              ▲
                              │ 1.1 m
                              ▼
 garage  ◀──── 1.1 m ────▶ [lifter] ◀──── 2.5–3 m ────▶ [side camera]
  door                    ═══bar═══                      and the PC
```

- **Side camera:** in line with the bar, 0.8 m high. It must see you from the floor to a bar held overhead.
- **Front camera:** 1.1 m high and very wide-angle, because it is so close.
- **GPU:** the pose model takes about 0.7 GB of memory per camera. Two cameras at 30 frames per second run with room
  to spare on an RTX 3090 Ti, **the only card tried so far**. A much smaller one may do: if you try, please tell us.

Details: [setup](setup/). Setups people have tried: [hardware](hardware/).

## What's in here

| | |
|---|---|
| [`metrics/`](metrics/) | What to measure for each exercise and how. **The heart of this repo.** Start with [squat depth](metrics/squat-depth.md) |
| [`setup/`](setup/) | Cameras, space, light, calibration, GPU, TV, watch, voice |
| [`hardware/`](hardware/) | Setups people have tried, and how well they worked |
| [`lessons.md`](lessons.md) | Tips, and the mistakes worth avoiding |
| [`tests/`](tests/) | How to check that your own version counts correctly |
| [`reference-code/`](reference-code/) | A dated copy of the working code, to read. Not maintained |

## What it can't do

- **It isn't a coach or a doctor.** It measures a few angles and times. It can't tell you whether a lift is safe for
  you, and it can't catch a bar. Use safeties.
- **The targets are one person's.** They were set on one lifter's body. Treat them as a starting point.
- **Most numbers haven't been checked for accuracy.** Every metric page says what is known and what isn't.
- **It makes mistakes.** Dark trousers on a dark floor, or plates in front of your feet, can cost you a rep.

## Contributing

Welcome, as a filled-in form or a pull request:

- **Metrics:** a new one, a better way to calculate one, or a measurement of how accurate one is. Copy
  [the template](metrics/_template.md).
- **Hardware:** what you used and how well it worked. Copy [the template](hardware/_template.md).

Corrections and lessons are welcome as issues. The code is **open source, but not open to contributions**: changes
to `reference-code/` are not accepted. More in [CONTRIBUTING](CONTRIBUTING.md).

This is a personal project, shared as it is. Replies aren't guaranteed.

## Licence

[MIT](LICENSE): use anything here however you like, as long as you keep the notice.
