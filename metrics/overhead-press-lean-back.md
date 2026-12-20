# Overhead press: lean back

| | |
|---|---|
| **Status** | tried |
| **Tells you** | Whether you leaned back to get the bar up |
| **Camera** | Side |
| **Unit** | Degrees |
| **Target** | 12° or less, set on one lifter |

## What it measures

How much further your torso leans during the rep than it did at the start of it.

## How to calculate it

**Points needed:** shoulders and hips.

```
lean back = highest torso tilt during the rep − torso tilt at its start
```

Take the **change**, not the tilt itself. From the side, someone standing straight already reads 5–7°, because the
shoulder and hip points aren't exactly above each other. Our first version used the plain tilt with a target of 10°,
and it flagged presses with a straight back.

## Target

**12° or less.** Most reps changed by 0–3°. The first rep from the rack changed by 4–9°, because the bar has to pass
your face. Above 12° is a clear lean.

## How far to trust it

| Error | Size | How it was found |
|---|---|---|
| Scatter | not measured | |
| Bias | not measured | The target was checked by eye on video, over 49 presses |
| Glitches | not measured | |

## Known problems

- **Staying leaned back.** If you don't stand up straight between reps, the next one is measured from the lean and
  looks fine.
- **The tilt has no direction.** Leaning forward by the same amount would count too.

## Tested with

One lifter, 49 presses. A 1080p webcam 2.5–3 m away, RTMPose-m.
