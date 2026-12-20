# Squat: descent

| | |
|---|---|
| **Status** | tried |
| **Tells you** | Whether you lowered the bar under control or dropped |
| **Camera** | Side |
| **Unit** | Seconds |
| **Target** | 0.8 s or more, set on one lifter |

## What it measures

The time from leaving the standing position to the bottom. It says nothing about how you stopped at the bottom.

## How to calculate it

**Points needed:** the same as for [depth](squat-depth.md).

```
descent = time of the far end − time of the start
```

The start is when the knee angle leaves 155°, not when you first move. So the number is a little shorter than what
you would time with a stopwatch.

## Target

**0.8 s or more.** In one session of 18 reps, the way down took 0.6–1.1 s. 0.8 is a line through the middle of that, to
slow the fastest ones. It isn't from a study. If you train slow descents, set it higher.

## How far to trust it

| Error | Size | How it was found |
|---|---|---|
| Live against a slower second pass | up to 0.3 s | The same videos, when the leg further from the camera was followed |
| Bias against a stopwatch | not measured | |
| Glitches | not measured | |

An error of 0.3 s is large next to a target of 0.8 s. Use it to spot a clear drop, not to compare 0.8 with 0.9.

## Known problems

- **A long stay at the bottom.** The lowest point can land anywhere in the pause, which adds to the time.

## Tested with

One lifter, 18 reps for the target. A 1080p webcam 2.5–3 m away, RTMPose-m.
