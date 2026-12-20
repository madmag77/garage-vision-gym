# Dumbbell row: lowering

| | |
|---|---|
| **Status** | tried |
| **Tells you** | Whether you lowered the dumbbell slowly |
| **Camera** | Side |
| **Unit** | Seconds |
| **Target** | 1.5 s or more, set on one lifter |

## What it measures

The time from the top of the row until the elbow is back to 145°.

## How to calculate it

**Points needed:** shoulder, elbow and wrist of the working arm.

```
lowering = time of the end − time of the far end
```

For a row, the far end is the smallest elbow angle. The end is when the angle passes 145° again, which is about 0.4 s
before the arm is fully straight.

## Target

**1.5 s or more.** With the missing 0.4 s, that is close to the common advice of "two seconds down".

## How far to trust it

| Error | Size | How it was found |
|---|---|---|
| Scatter | not measured | |
| Bias | reads about 0.4 s short of the full lowering | By design: it stops at 145° |
| Glitches | not measured | |

## Known problems

- **A pause at the top counts as lowering,** if the smallest angle comes early in the pause.
- **The far arm** hangs at 141–157° in our view, right at the rest line. Its times are less certain.

## Tested with

One lifter. A 1080p webcam 2.5–3 m away, RTMPose-m.
