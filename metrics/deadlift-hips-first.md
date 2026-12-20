# Deadlift: hips first

| | |
|---|---|
| **Status** | tried |
| **Tells you** | Whether your hips shot up before the bar did |
| **Camera** | Side |
| **Unit** | Degrees |
| **Target** | 5° or less, set on one lifter |

## What it measures

How much further your torso tips over between the bar leaving the floor and the bar reaching your knees. In a good
pull the back keeps its angle there, and the legs do the work. If the hips rise first, the back tips towards
horizontal and has to do it instead.

## How to calculate it

**Points needed:** shoulder, hip, knee and wrist. The wrist stands in for the bar.

**1. Find the floor.** Take the wrist's height, in torso lengths, over the 3 seconds before the rep starts. The floor
is its 10th percentile. A low percentile ignores a bar that is still on its way down from the rep before.

**2. Find the two moments.**

- *Bar off the floor:* the last frame where the wrist is within 0.05 torso lengths of the floor.
- *Bar at the knee:* the first frame after that where the wrist is as high as the knee.

**3. Measure.**

```
hips first = highest torso tilt between the two moments − torso tilt when the bar left the floor
```

**Why search for the floor?** A deadlift rep starts when the hip angle passes 115°, and by then the bar is nearly at
the knee. The bar left the floor up to a second earlier.

**For the second rep onwards,** start the 3 seconds no earlier than 0.3 s after the previous rep ended. Otherwise you
measure the floor while the bar is still coming down.

## Target

**5° or less.** Most pulls in one session tipped 1–7°, and one tipped 11°. The line was drawn to catch the larger
ones.

## How far to trust it

| Error | Size | How it was found |
|---|---|---|
| Scatter | not measured | |
| Bias | not measured | |
| Short rests between reps | 0.6° on average, at most 3° | The same pulls, with the rests cut to 2 s |

The target is close to the size of the error. Believe 10°, and don't worry about 6°. It still needs checking against
video by eye.

## Known problems

- **Taking the slack out of the bar.** The wrist creeps up before the plates leave the floor. One noisy frame then
  moved the result by 3–5°. The rolling median over 5 frames helped.

## Tested with

One lifter. A 1080p webcam 2.5–3 m away, RTMPose-m.
