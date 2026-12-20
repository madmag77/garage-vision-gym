# Counting reps

| | |
|---|---|
| **Status** | measured: 9 of 9 recorded sets (69 reps) were counted exactly in a live test |
| **Tells you** | How many full reps you did, and how many fell short |
| **Camera** | Side. With two calibrated cameras, 3D when both see you |
| **Unit** | Reps |

## The idea

Each exercise has one number that goes up and down with the rep, such as the knee angle in a squat. Give it three
lines:

- **Rest:** past this line you are at rest.
- **Far:** you must cross this for it to be a rep at all.
- **Full:** you must cross this for the rep to count. Otherwise it is a **partial** rep: shown, but not counted.

A rep is one trip from rest, past the far line, and back to rest.

```
 180° ─────╮                     ╭───── standing
 155° ─ ─ ─ ╲─ ─ ─ ─ ─ ─ ─ ─ ─ ╱─ ─ ─  rest line
 120° ─ ─ ─ ─╲─ ─ ─ ─ ─ ─ ─ ─ ╱─ ─ ─ ─ far line
  95° ─ ─ ─ ─ ╲─ ─ ─ ─ ─ ─ ─ ╱─ ─ ─ ─ ─ full line
  50°          ╰───────────╯            bottom
```

The gap between the lines is what makes it work. With a single line, a small wobble around it would count as several
reps.

## The lines we use

| Exercise | The number | Rest | Far | Full | Tried on real sets |
|---|---|---|---|---|---|
| Squat | knee angle | 155° | 120° | 95° | yes |
| Deadlift | hip angle | 115° | 150° | 160° | yes |
| Bench press | wrist height | 0.75 | 0.6 | 0.55 | yes |
| Overhead press | wrist height | 0.75 | 0.4 | 0.35 | yes |
| Dumbbell row | elbow angle | 145° | 110° | 90° | yes |
| Chest fly | wrist height | 0.6 | 0.3 | 0.1 | yes |
| Curl | elbow angle | 140° | 90° | 60° | yes, with mistakes (below) |
| Romanian deadlift | hip angle | 160° | 130° | 115° | no, a first guess |

Wrist height is in torso lengths ([basics](basics.md)). A deadlift rests with the bar on the floor, so its lines run
the other way: the rep goes **up** to 160° and counts when the bar comes back down.

**Yours will differ.** Record one set, look at how far the number really goes at each end, and leave some room on
both sides. Our overhead press had the full line at 0.25. Late in a hard set the bar came down to 0.28, and two real
reps were called partial.

## Smoothing

We use a [One Euro filter](https://gery.casiez.net/1euro/): strong smoothing when you are still, little when you
move. Too much smoothing eats fast reps. In a squat it made the way down look too short to be real.

## What isn't a rep

Most of the work is here. People walk about, load plates and sit up. These checks removed the false reps we saw:

| What happened | The check that stopped it |
|---|---|
| Jerks and single bad frames | A rep takes at least 0.5–1 s, depending on the exercise. For squats and deadlifts, each half takes at least 0.35 s |
| Walking out with the bar | A rep takes at most 8 s, and the bar moves sideways less than 0.35 torso lengths (squat, deadlift) |
| Picking up a plate looked like a squat | In a squat the higher hand stays above −0.4 wrist height |
| Moving dumbbells while standing looked like rows | In a row the torso tilt is at least 30° |
| Sitting up after racking looked like a bench press | In a bench press the torso tilt is at least 80° |
| Walking up to the camera looked like an overhead press | At the top, the elbow is at least 90° |
| Someone standing right at the camera | The torso is less than 0.35 of the picture's height |

Write every rejected rep to a log, with the reason. When a rep goes missing, that line tells you why.

## Sets

- **A set starts** with its first rep.
- **A set ends** after 8 s without a rep. Squats and deadlifts get 15 s, because people stop to breathe: pauses of
  8 and 10 s inside a set split it in two.

## One arm at a time

- **Rows and curls:** count each arm separately, in the same set. The resting arm often seems to copy the working
  one, so ignore a rep that only mirrors a bigger movement of the other arm.
- **Bench press and fly:** watch both arms and count each movement once, from the arm that moved more. The far arm is
  partly hidden and reads short.

## How far to trust it

| Test | Result |
|---|---|
| 9 recorded sets, played back at real speed (6 deadlift, 2 squat, 1 row; 69 reps) | all 9 exact |
| Time from the end of a rep to the count | half within 57 ms, 95% within 94 ms |
| Real workouts | usually right, with an occasional rep missed or added |

The lines for squat and deadlift were tuned on those same recordings, so the first row is kinder than a fresh test.

## Known problems

- **A busy GPU.** With other work on the same card, 12% of frames were dropped and sets were miscounted. Pausing the
  other work during workouts fixed that.
- **Plates in front of the feet.** In a deadlift the model guessed where the feet were, they jumped, and the tracker
  thought it was someone else. Follow a person by head, shoulders and hips, not by feet.
- **Turning round between arms.** In seated curls the front camera then sees your back. Its 3D arms were wrong, and
  reps became partial. Not solved yet.
- **Taking the bar off the rack** can count as the first bench press. Not solved yet.

## Tested with

One lifter. Two webcams at 30 frames per second, RTMPose-m with 26 body points.
