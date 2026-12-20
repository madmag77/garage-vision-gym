# Computer, TV, voice and watch

## The computer

One PC in the garage does everything: it reads the cameras, runs the pose model, counts, saves, and serves the screen.

| What we run | |
|---|---|
| Pose model | RTMPose-m with 26 body points, through [rtmlib](https://github.com/Tau-J/rtmlib), on ONNX Runtime |
| Finding the person | YOLOX, only every 5th frame. In between, the box comes from the last pose |
| GPU memory | about 0.7 GB for each camera |
| Speed | two 1080p cameras at 30 frames per second, with room to spare, on an RTX 3090 Ti |
| Delay | half of the reps show within 57 ms of finishing, 95% within 94 ms |

- **Finding the person is the slow part:** 15 of the 20 ms per frame. Doing it every 5th frame is what makes two
  cameras easy, and it changed no counts.
- **When the computer falls behind, drop frames.** Always work on the newest one. A queue makes the count late.
- **The smaller pose model was faster, but miscounted** 2 of our 8 test sets.
- **Use one process per camera,** so that a camera that hangs doesn't stop the other.
- **Check the licences.** The code of rtmlib, RTMPose and YOLOX is Apache 2.0. The data behind a model's weights can
  have its own terms.

## The TV

A small smart TV on the wall in front of you, showing a web page.

- **Make the rep count huge.** You read it with a bar on your back.
- **Before the set:** the weight, and two or three short cues. **After it:** the form numbers, green or amber.
- **Use a kiosk browser.** We use Fully Kiosk on a Fire TV.
- **Let it sleep.** A small program puts the TV to sleep after 10 minutes without a workout, and wakes it when one
  starts.

We began with a Raspberry Pi behind a monitor. It worked. The TV is one part instead of two.

## Voice

We say "squats" or "workout done" to a HomePod. It runs a shortcut on the phone, and the phone's app tells the
computer. With another speaker, or none, a big button on a phone does the same.

- **Use short phrases you would say anyway.**
- **Always have another way.** Voice can fail, so the watch and the phone can do everything too.
- **End a forgotten workout** by itself. Ours ends after 20 minutes without activity.

## Weights

The cameras don't read the plates. Each set starts with the weight from last time, and you change it by voice or on
the watch.

## Heart rate

The watch records a workout, and sends its heart rate to the computer every few seconds.

- **Keep three numbers per set:** at the start, the average, and the highest.
- **Expect gaps on the wrist.** Ours often records little or nothing in a heavy bench set, probably because of the
  grip and the bent wrist. A chest strap should do better.

## Storage

- **Save short clips of the sets,** from 5 s before the first rep to 2 s after the last. They are how you find out why
  a rep was missed.
- **Whole workouts are big:** 35–40 GB each for our two cameras.
- **Back up the workout database** to another machine. It is tiny, and you can't record it again.
