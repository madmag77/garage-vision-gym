# Deadlift: lowering

| | |
|---|---|
| **Status** | tried |
| **Tells you** | Whether you lowered the bar or let it drop |
| **Camera** | Side |
| **Unit** | Seconds |
| **Target** | 1 s or more, set on one lifter |

## What it measures

The time from leaving the lockout to the bar being back on the floor.

## How to calculate it

**Points needed:** shoulder, hip, knee and wrist.

- *Leaving the lockout:* the last frame where the hip angle is still within 3.5° of its highest value. (That is a
  tenth of the distance between the rest and far lines, 115° and 150°.)
- *Bar on the floor:* the first frame after the rep's end where the wrist is back within 0.05 torso lengths of the
  floor. How to find the floor is in [hips first](deadlift-hips-first.md).

```
lowering = time the bar is on the floor − time of leaving the lockout
```

The bar lands 0.7–1.4 s after the hip angle has passed the rest line. So wait for it before you report the rep. We
give up after 3 s.

## Target

**1 s or more.** Controlled reps took 1.4–2.2 s, so anything under 1 s is close to a drop. If you drop the bar on
purpose, turn this off.

## How far to trust it

| Error | Size | How it was found |
|---|---|---|
| Scatter | not measured | |
| Bias | not measured | |
| Glitches | not measured | |

## Known problems

- **Letting go of the bar.** The wrist stands in for the bar, so a bar dropped from the top isn't followed.

## Tested with

One lifter. A 1080p webcam 2.5–3 m away, RTMPose-m.
