# Bench press: lockout

| | |
|---|---|
| **Status** | tried |
| **Tells you** | Whether you straightened your arms at the top |
| **Camera** | Side |
| **Unit** | Degrees. 180° is a straight arm |
| **Target** | 160° or more, set on one lifter |

## What it measures

The elbow angle at the top of the press.

## How to calculate it

**Points needed:** shoulder, elbow and wrist, on the arm the rep was counted from.

```
lockout = median elbow angle over the 7 frames around the top
```

The top is the highest wrist just after the rep's end, so wait for it: it usually comes within a second.

## Target

**160° or more.** Arms that were straight by eye read 162–177°, most often about 175. The camera never shows a
perfect 180°, so don't ask for it.

## How far to trust it

| Error | Size | How it was found |
|---|---|---|
| Scatter | not measured | |
| Bias | straight arms read 3–18° short of 180° | 12 reps of one lifter whose arms were straight |
| Glitches | not measured | |

## Known problems

- **Only a side camera works.** From the front, the racks and the bench hide a lifter who is lying down.
- **Don't measure the descent this way.** The bar rests on your chest, so its lowest point lands anywhere in the
  pause. Our two ways of timing it differed by up to 4 s, so we left it out.

## Tested with

One lifter. A 1080p webcam 2.5–3 m away, in line with the bar, RTMPose-m.
