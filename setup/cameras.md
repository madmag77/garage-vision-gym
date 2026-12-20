# Space, cameras and light

## The side camera

This one does nearly all the work. Every form number on the TV comes from it.

- **Place:** in line with the bar, 2.5–3 m from you. Further is better, if you have the room.
- **Height:** about 0.8 m, tipped up a little. Ours is tipped up 9°.
- **It must see** your feet on the floor and a bar held overhead, about 2.3 m up. Check both before you fix it.
- **Keep it in line with the bar.** Seen at an angle, a thigh looks shorter and the knee angle is wrong.

## The front camera

Optional. With it you get 3D, which helps when one side of you is hidden. Ours is 1.1 m away, because that is all the
room there is, so it needs a very wide lens. At 1.1 m high, your feet and an overhead bar are equally far from the
middle of the picture.

It can't see you on a bench, and it sees your back when you turn round.

## What to look for in a camera

| | Why |
|---|---|
| **30 frames per second, steady, at 1080p** | A fast rep is over in a second. Ask for MJPEG: many webcams are slow without it |
| **Settings you can lock** | Exposure, gain and focus must not change by themselves |
| **Fixed focus, or focus you can lock** | Autofocus hunts, and it spoils a calibration |
| **Global shutter,** if you can | A moving bar isn't bent or smeared. Nice to have, not needed |
| **A 70–90° lens for the side** | We shrank our videos to imitate each lens. 75° and 90° counted as well as the original. 120° missed a rep |

A plain Logitech C920 worked as our side camera for a month. We now use two global shutter cameras,
which also need much less light. See [the hardware list](../hardware/).

## Light and clothes

This matters more than the camera.

- **Set the exposure by hand.** On automatic, a webcam in a dim garage drops to 10–20 frames per second.
- **Use 10 ms if your mains is 50 Hz,** or 8.3 ms for 60 Hz. Other short exposures flicker under many lamps.
- **Then raise the gain** until the picture is bright enough.
- **Stand out from the floor.** Black trousers and dark shoes on a black floor made the feet vanish, and a rep with
  them. Barefoot in the same place, the model was twice as sure of the ankles, and every rep counted.
- **Put a lamp on the camera's side** of the room, so it lights the side of you that the camera sees.

## Fixing the cameras

- **Use a rigid mount and tighten it.** One of ours sagged about 1° in a week, too slowly to notice. Another was
  knocked by 3°. Counting from one camera went on working. The 3D quietly stopped.
- **Keep a picture from the day you fixed it.** When something seems off, compare.
- **Give USB cameras their own good cables.** A bad plug gave us grey bands in the picture and a camera that
  disappeared. Long runs need an active extension.
- **Two identical cameras may have the same name** in Linux. Name them by USB port (`/dev/v4l/by-path/…`), and don't
  swap the plugs.
- **Mark your spot** on the floor with tape.

## Privacy

Turn the cameras on only during a workout, and keep the video at home. Tell anyone who trains with you.
