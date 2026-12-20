# Spotter: the garage checklist

One pass in the garage, with the box running, the iPhone and the HomePod mini. Tick each line; write down what
failed next to it. A phrasing that Siri gets wrong more than once is dropped or replaced in
`Spotter/Intents.swift` (and in the table in `README.md`).

## 1. Setup from the dashboard link

- [ ] Install with `tools/install <device>` (README, "Device"). Open Spotter: the setup screen shows.
- [ ] Paste the dashboard link (`http://BOX_IP:8090/#token=…`, the kiosk's). The address and token fields fill in.
- [ ] Tap Test connection, allow the Local Network prompt, and test again if it said "Server not reachable". Without
      that permission nothing, neither the app nor Siri, can reach the box. It should say "Connected to the gym server".
- [ ] Save: the session screen shows, "Connected to the gym server".
- [ ] On the device, tap inside a setup text field that already has focus: the cursor moves to where you tapped.
      (Not checked in the simulator.)
- [ ] Gear → setup shows "Stored token ends in ••••xxxx" (the last 4 only). Close returns.
- [ ] With a connection stored: gear → paste a new dashboard link → Test connection → Save. The new token replaces
      the stored one (the last 4 change).

## 2. Each phrase, on the iPhone, then on the HomePod mini

Say "Hey Siri, …" for each. On the HomePod, the phone is locked in a pocket.

- [ ] First, "Hey Siri, Spotter start a workout" **to the iPhone**: Siri asks whether Spotter may run commands. Allow
      it. Before that, the HomePod answers "On it", then "I can't connect to your phone" (README, "The HomePod").

| Phrase | iPhone | HomePod |
|---|---|---|
| Spotter start a workout | [ ] | [ ] |
| Start a workout with Spotter | [ ] | [ ] |
| Spotter start | [ ] | [ ] |
| Spotter squats | [ ] | [ ] |
| Spotter RDLs | [ ] | [ ] |
| Spotter bench | [ ] | [ ] |
| Spotter shoulder press | [ ] | [ ] |
| Switch to deadlifts in Spotter | [ ] | [ ] |
| Spotter end set | [ ] | [ ] |
| Spotter set done | [ ] | [ ] |
| Spotter weight → "102.5" | [ ] | [ ] |
| Change weight in Spotter → "105" | [ ] | [ ] |
| Spotter I'm done | [ ] | [ ] |
| Spotter end workout | [ ] | [ ] |
| Spotter workout done | [ ] | [ ] |

### "Done" versus "end set", and the weight phrasing

- [ ] "Spotter I'm done" and "Spotter workout done" end the WORKOUT. To end a SET, say "Spotter end set" or "Spotter
      set done". Watch whether Siri confuses "set done" with "done" (ends the workout by mistake, or asks something
      else); write down what it did.
- [ ] "Spotter weight" → Siri asks "How many kilos?" → answer each of these in turn and note which work:
      "a hundred and five" [ ], "one oh two point five" [ ], "105 kilos" [ ].
- [ ] HomePod: every command above works with the phone locked in a pocket.

## 3. A full workout by voice (HomePod)

- [ ] "Spotter start a workout" → "Workout started."
- [ ] "Spotter squats" → "Squats." or "Squats. Set 1 at K kilos."
- [ ] "Spotter weight" → "How many kilos?" → "100" → "100 kilos for set 1."
- [ ] Sets of squats; after one, "Spotter end set" → "Set N saved: R reps at 100 kilos."
- [ ] "Spotter bench" → "Bench press. …"
- [ ] A set of bench; "Spotter end set" → "Set 1 saved: …"
- [ ] "Spotter end set" again, with no set open → "No set is in progress."
- [ ] "Spotter I'm done" → "Workout done: 2 exercises, S sets, M minutes."

## 4. The phone follows live

- [ ] Throughout section 3 the phone screen shows the workout timer, the exercise, each rep as it is counted, the
      weight, today's sets and the rest timer, without touching it.
- [ ] −2.5, −1, +1 and +2.5 change the weight by that much, and the dashboard shows the same weight.
- [ ] Change exercise lists the 7; picking one switches the dashboard too.
- [ ] End workout asks first; confirming ends it and the idle screen shows the last workout's date and length.

- [ ] VoiceOver on the session screen: the rep counter reads "6 reps" (with 6 on the screen), and the set, workout
      and rest timers read sensibly (as a duration, not digits one by one).

## 5. Failures

- [ ] The box down (stop core): "Hey Siri, Spotter end set" → "I can't reach the gym server." The phone shows
      "Reconnecting…" over the last screen, and recovers by itself when core is back.
- [ ] A wrong token (gear → type a wrong token → Test connection): "Wrong token", and Save stays disabled.
- [ ] A wrong token stored (change `GYM_API_TOKEN` on the box, or save one while core is on a test token): "Hey
      Siri, Spotter start" → "Spotter isn't connected. Open the app to set it up." Opening the app shows setup
      with "Wrong token".
- [ ] Disconnect: the setup screen shows; Siri says "Spotter isn't connected. Open the app to set it up."

## Apple Watch

Install per README, "Device" (My Watch → Available Apps → Install, or Automatic App Install).

- [ ] The Watch's own Local Network prompt (if shown): allow it.
- [ ] Health permission, on the Watch's first run: share workouts, read heart rate and active energy.
- [ ] 1. Credentials reach the Watch after setup on the iPhone, with only the iPhone app opened.
- [ ] 2. Siri start on the HomePod: the session opens, and the Watch workout starts by itself, or on opening the app.
- [ ] 3. Start on the Watch with no session: both start, and the TV shows the workout.
- [ ] 4. Start on the Watch while a session is open: it joins.
- [ ] 5. Crown and Set on a barbell lift (2.5 kg) and a dumbbell lift (1 kg): the TV shows the new weight.
- [ ] 6. Exercise change from the Watch; End set from the Watch.
- [ ] 7. End workout on the Watch; end by Siri; end by the 20 minute timeout: the Watch workout ends each time.
- [ ] 8. The workout in Health: strength training, heart rate, calories, the right start time; on the session,
      `health_workout` is `apple_health` with its UUID.
- [ ] 9. Wi-Fi off on the Watch with the iPhone near, then both away: the "No server" mark, no lost heart rate.

## Manual exercises and History (2026-12-08)

During one workout, with the box, the TV, the iPhone and the Watch:

- [ ] Watch: the exercise list shows "Farmer's walk · m", "Side plank · s", "Pull-ups · reps".
- [ ] Watch: pick Farmer's walk. The Crown dials the total in both hands in 1 kg steps (two 30 kg dumbbells: 60).
      Tap Start set: the timer runs and REC shows; the TV shows "Farmer's walk · set N" with the timer and ● REC.
- [ ] Walk, then End set: the Watch shows the saved metres (the last set's, or 0 the first time). Turn the Crown to the
      real distance (steps of 5) and tap Done. The phone's Today and the TV's set table show "40 m · 60 kg".
- [ ] Watch: pick Side plank (no weight shown). Start set, hold, End set: the seconds are the hold's. Done without
      turning sends nothing; the TV's table shows "45 s".
- [ ] iPhone: pick Pull-ups, + 2.5 twice: the weight shows "+5 kg". Start set in the sheet, End set, + / − the reps,
      Done: the table shows "8 reps · +5 kg".
- [ ] Siri on the iPhone: with a manual exercise chosen, "Spotter start set" → "…, set N started."; "Spotter end set"
      → "Set N saved: … metres/seconds/reps …". With squats chosen, "Spotter start set" → "No need: …". Write down
      if Siri took "Spotter start set" for "Spotter start".
- [ ] Clips: on the box, the farmer's walk and side plank sets have clip folders under `/data/gym-app/recordings/`.
- [ ] History, during the workout: the workout is at the top, marked LIVE. Delete one set (swipe, confirm): it goes,
      later sets move up, and the TV's table updates. Try to change the set in progress: "Finish the set first."
- [ ] History, after the workout: add a set under a block (+ Add set) and an exercise at the end (+ Add exercise); edit
      a set's weight; relabel a squat block to deadlift and back. Each shows at once; 🎥 marks sets with clips.

## Progress and the saved heart rate (2026-12-18)

- [ ] Progress, Calendar: the days trained are marked; a day opens its workout, also one from 2025.
- [ ] Progress, Exercises: an exercise's tiles change the chart; a finger on the chart reads each workout's number.
- [ ] Progress, Muscles: this week's bars with the usual week's marks; a muscle lists its exercises; the arrows change
      the week. An exercise's page ends with its muscles, your cues and "How to".
- [ ] After a workout ended on the Watch: every set in History has its ♥ numbers within a minute, also sets that had
      none on the TV during the workout.

## Done when

- [ ] A whole workout ran by voice through the HomePod with Spotter's built-in commands (no hand-made
      shortcuts), and the phone screen followed it live.
