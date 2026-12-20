# Squat: depth

| | |
|---|---|
| **Status** | measured, partly: scatter and lag are known, the true joint angle has not been checked |
| **Tells you** | How deep you went on each rep |
| **Camera** | Side |
| **Unit** | Degrees. 180° is a straight leg; a smaller number is deeper |
| **Target** | 55° or less, set on one lifter |

## What it measures

The smallest angle of your knee during the rep: between the line from knee to hip and the line from knee to ankle.

![The knee angle at the bottom of a squat](images/squat-depth.svg)

It is a stand-in for depth, not the powerlifting rule. That rule asks whether the crease of your hip drops below the
top of your knee. The knee angle that matches it depends on the length of your legs and on how far your knees travel
forward. So find your own number: film one rep that you judge to be parallel, and read its angle.

## How to calculate it

**Points needed:** hip, knee and ankle of one leg, from the side camera. Skip a frame if the pose model's confidence
in any of the three is below 0.3.

**The angle,** for each frame, where `H`, `K` and `A` are hip, knee and ankle in pixels:

```
u = H − K        v = A − K
angle = arccos( (u · v) / (|u| · |v|) )
```

**The rep.** The same angle counts reps. A rep starts when it leaves 155° and ends when it comes back. It only counts
if it got to 95° or less on the way; otherwise it is a partial rep.

**Depth** is the lowest angle between that start and end, after a rolling median over 5 frames. The median stops one
bad frame from making a rep look deeper than it was.

```python
import numpy as np

def knee_angle(hip, knee, ankle):
    """Degrees per frame. Each argument is an array of (x, y), one row per frame."""
    u, v = hip - knee, ankle - knee
    cos = (u * v).sum(axis=1) / (np.linalg.norm(u, axis=1) * np.linalg.norm(v, axis=1))
    return np.degrees(np.arccos(np.clip(cos, -1, 1)))

def depth(angles, start, end):
    """The lowest angle from frame `start` to frame `end`. `angles` is NaN where the leg wasn't seen."""
    smooth = np.full(len(angles), np.nan)
    for i in np.flatnonzero(~np.isnan(angles)):
        smooth[i] = np.nanmedian(angles[max(0, i - 2) : i + 3])
    return np.nanmin(smooth[start : end + 1])
```

**Check your version:** hip (300, 610), knee (500, 600), ankle (385, 764) should give **52.1°**.

**Which leg?** Use the one the model is surer of, usually the one nearer the camera, and keep it. If you choose again
in every frame, the number jumps between the two.

## Target

**55° or less.** The lifter it was set on looks about parallel at 52°. The extra 3° leave a little room for error.
Yours may well differ.

## How far to trust it

Compare your own reps with each other, or this week with last week. Don't read much into the exact number: we expect
it to be within about 5°, usually on the shallow side, but nobody has checked it against a real measurement of the
joint.

| Error | Size | How it was found |
|---|---|---|
| Scatter | about ±1° on 25 of 26 reps | Live readings against a slower second pass over the same videos: one lifter, 4 sets |
| Bias: live lag | reads 2–3° too shallow | The same comparison. Live processing is smoothed and takes shortcuts to keep up, which costs a little at the bottom |
| Bias: knees pointing out | reads about 1–4° too shallow at 25° out, 3–8° at 35° | Calculated, for a shin leaning 30–40° forward; the more it leans, the bigger the error. From the side, a leg turned outwards looks narrower. 3D avoids this |
| Bias: the model's idea of where a joint is | not measured | The hip is the hardest to place, because clothes hide it |
| Glitches | 1 rep in 26 was 16° off | The same reps |

Both passes used the same pose model, so a mistake the model makes every time would not show up in the first two rows.

**How you could help:** film a held squat and measure the knee with a goniometer, at two or three depths.

## Known problems

- **Dark legs on a dark floor.** In black trousers and dark shoes on a black floor, the ankles disappeared at the
  bottom. The angle jumped, one real rep was not counted, and depths came out as wrong as 21° and 92°.
  - *What helped:* feet don't move during a squat. When the model is unsure of an ankle (confidence below 0.5), use
    the place where it was last seen clearly: the median of its last 3 seconds.
  - *What helps more:* light on your legs, and clothes that stand out from the floor.
- **The far leg.** It is partly hidden behind the near one, and read 4–8° differently in some sets.
- **Picking up a plate looks like a squat.** Both bend the knee to about 90°. Check the hands: in a squat they are up
  at the bar. We drop a rep if the higher hand is more than 0.4 torso lengths below the shoulder.
- **A breather splits the set.** One pause between reps lasted over 10 seconds. We wait 15 before ending a set.

## Tested with

One lifter. A 1080p webcam at 30 frames per second, 2.5–3 m away and 0.8 m high.
RTMPose-m through [rtmlib](https://github.com/Tau-J/rtmlib), with 26 body points.
