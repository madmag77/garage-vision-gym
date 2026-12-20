# A single garage with a 3090 Ti

| | |
|---|---|
| **Computer** | A desktop PC with 28 CPU threads, Ubuntu, Docker. Always on |
| **GPU** | RTX 3090 Ti, 24 GB. Far more than needed, it was already there |
| **Side camera** | ELP USBGS1200P01-KL36IR: 1920 × 1200, global shutter, sees 96° × 58°. 2.5–3 m away, 0.8 m high |
| **Front camera** | ELP USBGS1200P01-H120: 1920 × 1200, global shutter, sees 127° × 94°. 1.1 m away, 1.1 m high, on a 5 m active USB cable |
| **Pose model** | RTMPose-m, 26 body points, rtmlib "balanced" on ONNX Runtime with CUDA |
| **Screen** | A 32-inch Xiaomi Fire TV with Fully Kiosk Browser |
| **Voice and watch** | HomePod mini, iPhone and Apple Watch, with our own app |

## How well it works

| | |
|---|---|
| Frames per second | a steady 30 from both cameras |
| GPU memory used | about 1.4 GB for two cameras |
| Delay from the end of a rep to the count | half within 57 ms, 95% within 94 ms (measured with earlier cameras) |
| Reps counted correctly | 69 of 69 in recorded sets. Usually right in real workouts |

## Used before

- **Logitech C920** as the side camera: good. It needs more light, and its focus has to be locked.
- **Logitech C310:** asked for 1080p, it gave a smaller picture without saying so. Check what you really get.
- **Raspberry Pi 4 with Camera Module 3 Wide** as the front camera, over the network: it worked. But it added a second
  computer, a second clock and about 85 ms of delay. A USB camera is simpler.

## What I'd do differently

- Begin with one side camera, and fix it to something that can't move.
- Put a light on the camera's side from the first day.
- Skip the Raspberry Pi.
