# Squat: forward lean

| | |
|---|---|
| **Status** | tried |
| **Tells you** | How far your torso tipped forward |
| **Camera** | Side |
| **Unit** | Degrees from vertical |
| **Target** | 35° or less, set on one lifter |

## What it measures

The largest torso tilt during the rep. Everyone leans in a squat, and people with long thighs lean more. A rep that
leans much more than your others is the interesting one: often the hips came up before the chest.

## How to calculate it

**Points needed:** shoulders and hips.

```
lean = highest torso tilt between the start and the end of the rep
```

Torso tilt and the rolling median are in [basics](basics.md).

## Target

**35° or less.** In one session of 18 reps the lean was 22–30°, so this flags a rep that is clearly different. Measure a few of
your good reps and add about 5°. A low-bar squat needs a higher number.

## How far to trust it

| Error | Size | How it was found |
|---|---|---|
| Scatter | not measured | |
| Bias | not measured | |
| Glitches | not measured | |

## Known problems

- **The line from hip to shoulder isn't your spine.** It can't tell a straight back from a rounded one.

## Tested with

One lifter, 18 reps for the target. A 1080p webcam 2.5–3 m away, RTMPose-m.
