# Calibration

You need this only to combine two cameras into 3D. With one side camera, skip this page.

Calibration answers three questions: how each lens bends the picture, where the cameras are, and how far apart their
clocks are.

## What you need

A **ChArUco board**: a chessboard with small markers in the white squares. OpenCV can draw one and find it in a
picture. Ours has 6 × 6 squares of 85 mm, printed on several sheets and glued to the flat side of a big box.

- **Make it big.** At 2.5 m our camera could only just read the 85 mm squares.
- **Make it flat and stiff,** and measure the squares after printing. Printers change the size a little.

## The steps

1. **Lock everything:** focus, resolution, and the camera mounts.
2. **Each lens.** Hold the board in front of one camera and move it slowly: near, far, tilted, and into every corner
   of the picture. Our error is about 0.5 pixels.
3. **Both positions.** Hold the board where both cameras see it, in about 20 different places.
4. **The clocks.** Wave an arm and compare the movement in both videos. Ours were 2–20 ms apart.
5. **Which way is up.** Use something truly vertical that both cameras see, such as a door frame. We first assumed
   the side camera was level. It was pointing up by about 5°.

**Show the cameras on the TV while you do this,** with a message saying what to do next. Alone in a garage, you can't
hold a board and read a laptop. This one thing made calibration pleasant.

## Check it

- **Put each 3D point back into both pictures.** It should land close to the point the model found. We accept a 3D
  point when it lands within 20 pixels, and use the side camera alone when it doesn't.
- **Measure your bones.** Your shin shouldn't change its length during a squat. Ours stayed within 2–5%.
- **Watch the share of reps counted in 3D.** When it falls, a camera has moved.

Do it again whenever a camera moves.
