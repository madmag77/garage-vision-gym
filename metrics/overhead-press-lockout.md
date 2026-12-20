# Overhead press: lockout

| | |
|---|---|
| **Status** | tried, and weak: it only catches a press that is clearly unfinished |
| **Tells you** | Whether you finished the press |
| **Camera** | Side |
| **Unit** | Degrees. 180° is a straight arm |
| **Target** | 135° or more, set on one lifter |

## What it measures

The elbow angle at the top, as in the [bench press](bench-press-lockout.md), and calculated the same way.

## Target

**135° or more.** That looks low, and it is. Arms that were straight on video read anywhere from 142° to 170°. We
started at 165°, and it flagged good reps.

## How far to trust it

| Error | Size | How it was found |
|---|---|---|
| Scatter | up to 10° on one rep | The same video, processed live and frame by frame |
| Bias | straight arms read 10–38° short of 180° | 49 presses, checked by eye on video |
| Glitches | not measured | |

## Known problems

- **The shoulder slides behind the head.** With the arm overhead, the side camera can't see where the shoulder is, so
  the angle comes out too small. A slightly bent arm and a straight one look the same.

**How you could help:** a camera behind you, or a 3D measurement, may do this much better.

## Tested with

One lifter, 49 presses. A 1080p webcam 2.5–3 m away, RTMPose-m.
