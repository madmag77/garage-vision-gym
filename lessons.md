# Lessons

What we would tell ourselves at the start.

## Start smaller than you want to

- **One side camera is enough.** We built two cameras and 3D early. Every form number still comes from the side
  camera.
- **Count first, coach later.** If the count is wrong, nobody believes the form numbers.
- **You need no training data.** A ready-made pose model and a few thresholds were enough for nearly every lift here.

## Trust the video, not the theory

- **Record your own sets, and count them by hand.** Many of the thresholds we guessed turned out wrong.
- **When a number looks wrong, watch the rep.** Our "torso lifted" warning on rows was a shoulder rolling. Our "leaned
  back" warning on presses was a lifter standing straight.
- **You miscount too.** On one set the video showed that the system was right and the lifter wasn't.

## Most false reps come from between the sets

Loading plates, sitting up, walking to the camera: they all look a bit like a rep. Ask what is true of the real lift
and false of everything else. Hands are up in a squat. The body is flat in a bench press. One simple rule each was
enough. See [counting reps](metrics/counting-reps.md#what-isnt-a-rep).

## When a rep goes missing

Look in this order. It is usually one of the first three.

1. **The log of rejected reps.** It names the rule.
2. **Was the computer busy?** Look at the dropped frames.
3. **Could the camera see you?** Look for dark legs, or plates in front of your feet.
4. **Is a threshold too tight?** Tired reps are shorter than fresh ones. Leave room for the last rep of a hard set.

Change one thing. Then run **all** your recorded sets again, because a fix for one lift easily breaks another.

A missed rep may come out right when you play the video again, because the live system drops different frames each time.
Add a little noise to the points, and run the set many times.

## Coaching on a screen

- **Say what to do, not what went wrong.** "Elbow to your back pocket" works. "Twist: 31°" is for later.
- **Two or three cues, before the set.** Nobody reads during one.
- **Don't flag good reps.** A warning that is wrong twice is ignored for ever. When unsure, we make the target looser.
- **Don't let the number become the goal.** A deeper squat isn't always a better one.

## Things that surprised us

- **The garage changes.** Cameras sag, cables loosen, and you buy black trousers.
- **3D fails quietly.** When a camera moved, the counting went on from the side camera, and nobody noticed for days.
  Show a warning.
- **A shared GPU hurts.** We train other models on the same card. They now pause by themselves when a workout starts.
