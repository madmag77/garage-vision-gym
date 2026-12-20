# Chest fly: depth

| | |
|---|---|
| **Status** | tried |
| **Tells you** | Whether your hands came down to shoulder level |
| **Camera** | Side |
| **Unit** | Degrees. 0° is the arm straight up, 90° is the hand level with the shoulder |
| **Target** | 90° or more, set on one lifter |

## What it measures

How far the arm has come down from straight up, at the bottom of the fly.

## How to calculate it

**Points needed:** shoulder and wrist of the working arm.

In a fly the arm swings **towards** the side camera, so it looks shorter than it is, and its angle in the picture
means little. Its height is still right. So compare the height with the arm's full length:

1. `arm`: the 95th percentile of the distance from shoulder to wrist, over the rep and the 3 seconds before it. The
   arm is straight up then, and shows its full length.
2. `rise`: how many pixels the wrist is above the shoulder. It is negative below the shoulder.

```
arm angle = 90° − arcsin( rise / arm )
depth     = median arm angle over the 7 frames around the bottom
```

Limit the fraction to between −1 and 1 first.

**Check your version:** with an arm of 300 pixels, a wrist 30 pixels below the shoulder gives **95.7°**.

It works on a flat or a sloping bench, because it uses the vertical in the picture, not your torso.

## Target

**90° or more:** hands level with the shoulders. Most reps read 85–104°. Going lower isn't always better. Stop where
your shoulders are comfortable.

## How far to trust it

| Error | Size | How it was found |
|---|---|---|
| Scatter | not measured | |
| Bias | a few degrees expected | An estimate. The near hand is closer to the camera than the shoulder, so it looks further from it |
| Glitches | 1 rep in 23 read 120° | The dumbbell's plate hid the wrist |

## Tested with

One lifter, 23 reps on a bench at 25°. A 1080p webcam 2.5–3 m away, RTMPose-m.
