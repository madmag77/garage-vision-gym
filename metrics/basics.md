# The building blocks

Every metric here is made from the same few pieces. Build these once, and a new metric is a line or two.

## The body points

The pose model gives each point as `x`, `y` (pixels, `y` points **down**) and a confidence from 0 to 1. The metrics
use the shoulder, elbow, wrist, hip, knee and ankle of each side.

- **Skip a point below 0.3.** A metric that needs a skipped point has no value in that frame.
- **The working side** is the side of the body the rep was counted from. Choose it once and keep it. We switch only
  when the other side has been clearly more confident for a full second.

## What you can measure in a frame

| Name | What it is |
|---|---|
| **Knee angle** | at the knee, between the hip and the ankle. 180° is straight |
| **Hip angle** | at the hip, between the shoulder and the knee |
| **Elbow angle** | at the elbow, between the shoulder and the wrist |
| **Torso tilt** | how far the line from hip to shoulder is from vertical. 0° is upright, 90° is lying down |
| **Wrist height** | how far the wrist is above the shoulder, divided by the torso length. Negative is below |

**Torso length** is the distance from shoulder to hip in the picture. Dividing by it makes heights work at any
distance from the camera.

```python
import numpy as np

def joint_angle(a, joint, b):
    """Degrees at `joint`, per frame. Each argument is an array of (x, y), one row per frame."""
    u, v = a - joint, b - joint
    cos = (u * v).sum(axis=1) / (np.linalg.norm(u, axis=1) * np.linalg.norm(v, axis=1))
    return np.degrees(np.arccos(np.clip(cos, -1, 1)))

def torso_tilt(shoulder, hip):
    v = shoulder - hip
    return np.degrees(np.arctan2(np.abs(v[:, 0]), -v[:, 1]))

def wrist_height(wrist, shoulder, hip):
    return (shoulder[:, 1] - wrist[:, 1]) / np.linalg.norm(shoulder - hip, axis=1)
```

For the torso tilt, use the midpoint of both shoulders and of both hips when all four are seen. Otherwise use one
side. Never join the shoulder of one side to the hip of the other.

**Check your version:** shoulder (420, 300), hip (300, 500) and wrist (430, 180) should give a torso tilt of
**31.0°** and a wrist height of **0.51**.

## The moments of a rep

Counting a rep gives you its times for free. See [counting reps](counting-reps.md).

| Moment | What it is |
|---|---|
| **Start** | the rep leaves the rest position |
| **Far end** | the furthest point: the bottom of a squat, the lockout of a deadlift, the top of a row |
| **End** | back in the rest position |
| **Top** | for a press: the highest point just after the end, where the arms are locked out |

## Taking a number from noisy frames

One bad frame must never decide a result. Two habits prevent most of it:

- **At a moment,** take the median of 7 frames: the nearest one and 3 on each side.
- **Over a stretch,** such as the lowest angle in a rep, first run a rolling median over 5 frames. Then take the
  lowest or highest.

If a number can't be measured, show nothing. Don't guess, and don't count it as a miss.
