# Dumbbell row: twist

| | |
|---|---|
| **Status** | measured, partly: checked against 3D, not against a true measurement |
| **Tells you** | Whether your shoulders turned as you pulled |
| **Camera** | Side |
| **Unit** | Degrees |
| **Target** | 20° or less, set on one lifter |

## What it measures

How much the working shoulder rolls up from the start of the pull to the top. A small roll is normal. A large one
means you are turning your body to lift the weight.

## How to calculate it

**Points needed:** both shoulders and both hips.

**The roll,** for each frame. `drop` is how many pixels the working shoulder is above the other one. `torso` is the
average of the two shoulder-to-hip distances:

```
roll = arcsin( drop / (0.74 × torso) )
```

Limit the fraction to between −1 and 1 first.

**The twist:**

```
twist = roll at the top − roll at the start
```

Each is the median of 7 frames.

**What is 0.74?** It turns the width of your shoulders into torso lengths as this camera sees them. We found it by
comparing with 3D. It depends on your build and your camera, so fit your own if you have two cameras. Otherwise use
0.74 and compare your reps only with each other.

**Check your version:** working shoulder (500, 400), its hip (700, 420), other shoulder (510, 450), other hip
(705, 440) should give a roll of **19.9°**.

## Target

**20° or less.** Full reps read 20–42° when this target was set, so it asks for a change. The cue that goes with it:
keep both shoulders level.

## How far to trust it

| Error | Size | How it was found |
|---|---|---|
| Against 3D | within 1.8° for half of the frames, 3.4° for nine in ten | 1,164 frames where both cameras saw both shoulders |
| Bias of the 3D itself | not measured | |
| Glitches | not measured | |

The 0.74 was fitted on those same frames, so another session may agree a little less well.

## Known problems

- **Our first version was wrong.** It measured the torso tilt and said "torso lifted". The torso had hardly moved, by
  0–3°. The shoulder was rolling, and that pulled the midpoint of the shoulders up with it.

## Tested with

One lifter. A 1080p webcam 2.5–3 m away for the metric, and a second one in front for the 3D. RTMPose-m.
