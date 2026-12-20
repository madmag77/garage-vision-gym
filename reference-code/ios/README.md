# Spotter (iOS)

The gym's iPhone app. Its built-in Siri commands run a workout on core by voice, from the phone or the HomePod
mini, with no hand-made shortcuts. Its session screen follows the workout live, as the wall dashboard does.

Stage 1 of M4 (spec: `docs/superpowers/specs/2026-11-21-spotter-ios-stage1-design.md`, plan:
`docs/superpowers/plans/2026-11-21-spotter-ios-stage1.md`). Stage 2 adds the Apple Watch app (spec:
`docs/superpowers/specs/2026-12-03-spotter-watch-stage2-design.md`). Manual exercises (the lifter starts and ends the set;
the number is corrected after End) and the History tab, where sets are changed, deleted and added during and after a
workout: `docs/superpowers/specs/2026-12-08-manual-exercises-and-editing-design.md`.

## Siri commands

They work as soon as the app is installed. Every phrase has the app's name in it.

| Command | Say | Spotter answers |
|---|---|---|
| Start | "Spotter start a workout", "Start a workout with Spotter", "Spotter start" | "Workout started." / "Your workout is already running, N minutes in." |
| Exercise | "Spotter squats", "Switch to bench press in Spotter" | "Squats. Set 3 at 100 kilos." / "Squats." |
| End set | "Spotter end set", "Spotter set done" | "Set 3 saved: 8 reps at 100 kilos." / "No set is in progress." |
| Start set | "Spotter start set", "Spotter start the set" | "Farmer's walk, set 2 started." / "No need: the set starts with your first rep." (a counted exercise) |
| Weight | "Spotter weight", "Change weight in Spotter", then the number when asked "How many kilos?" | "102.5 kilos for set 4." |
| Done | "Spotter I'm done", "Spotter end workout", "Spotter workout done" | "Workout done: 2 exercises, 7 sets, 48 minutes." |

"End set" on a manual exercise says the number core saved: "Set 2 saved: 40 metres at 60 kilos.", "Set 1 saved: 45
seconds.", "Set 3 saved: 8 reps with 10 kilos added." (a bodyweight exercise's weight is added weight). Correct it on
the Watch's Crown, in the phone's sheet or in History.

Exercises and what Siri hears: squats (squat), deadlifts (deadlift), Romanian deadlifts (RDL, RDLs), bench press
(bench), overhead press (OHP, shoulder press), dumbbell rows (rows), chest flys (chest fly, flys, flyes), curls
(bicep curls); and the manual ones: farmer's walk (farmer's carry), dead bugs, dragon flags, side plank, pull-ups (pull-up). The slugs are core's, from `vision/src/gymvision/exercises.yaml`; `ExerciseTests` fails if the two
differ.

Siri takes only these exact phrases: App Shortcuts flexible matching is off (`Spotter.xcconfig`), because it chose
an exercise close in meaning rather than the one said ("Spotter squats" ran dumbbell rows). A phrase Siri does not
recognise does nothing, or Siri asks "Which exercise?"; it never picks another exercise. Each answer starts with the
exercise's name, so a wrong one is heard at once.

Errors are one sentence and change nothing: "No workout is running. Say 'Spotter start a workout' first.", "I can't
reach the gym server.", "Spotter isn't connected. Open the app to set it up." (no credentials, or a wrong token),
"The gym server has a problem right now." (core's database), or core's own reason when it is short.

## The HomePod

For the HomePod mini to run the commands:
- set it to recognise the user's voice: Home app → Home Settings → People → the user → Recognize My Voice;
- turn on Personal Requests there too.

The commands run on the iPhone, locked or not: the HomePod hands each one to the phone, which runs Spotter in the
background. The credentials are in the Keychain, readable after the first unlock since the phone started.

**Say the first command to the iPhone, not the HomePod.** The first time Spotter's commands run, Siri asks on the
phone whether Spotter may run them. Until that is allowed, the HomePod answers "On it", then "I can't connect to your
phone". After saying yes once on the iPhone, the HomePod works too.

If the HomePod still says "I can't connect to your phone":
- iPhone: Settings → your name → Find My → **Use This iPhone as My Location** (the HomePod hands requests to that
  device);
- Bluetooth on, and the same Wi-Fi as the HomePod;
- Home app → Home Settings → People → you → Personal Requests: the HomePod on, Require Authentication off (or
  requests wait for the phone to be unlocked).

## Setting it up on the phone

Open Spotter and paste the dashboard link, the one the kiosk opens: `http://BOX_IP:8090/#token=<GYM_API_TOKEN>`
(`deploy/README.md`). The address and token fields can also be typed. Then:
1. Test connection checks `GET /healthz` (it must answer `ok` with a `version`), then `GET /sessions/current` with
   the token.
2. Save keeps the pair in the Keychain. Save is enabled only after a test passes.
3. iOS asks once for local network access. Allow it.

The gear button reopens setup. It shows only the token's last 4 characters. Disconnect forgets the pair.

App Transport Security is relaxed for local-network hosts only (`NSAllowsLocalNetworking`), because core speaks
plain HTTP and `ws://` on the LAN. If a raw IP address is ever refused where the box's `.local` name works, use the
name.

## Architecture

The Composable Architecture.

- `AppFeature` (`AppFeature.swift`) is the one reducer, over `AppState` (`AppState.swift`): the route (setup or
  session), the connection (server and the token's last 4, never the token), the live snapshot exactly as core sends
  it (`LiveState.swift`), the link status and the last session. `SetupFeature` is its child.
- Three dependency clients are the only code that touches the world, and each is replaced in tests:
  - `CoreClient` (`CoreClient.swift`): core's REST API, `Authorization: Bearer`, 8 s timeouts, errors as
    `CoreError`.
  - `LiveClient` (`LiveClient.swift`): `WS /live`. It authenticates first, pings every 15 s, yields each snapshot,
    and reconnects after 1, 2, 4, 8, then 15 s. A 4401 close (wrong token) stops it.
  - `CredentialsClient` (`Credentials.swift`): one Keychain item, `AfterFirstUnlockThisDeviceOnly`.
- The App Intents (`Intents.swift`) **do not use the store**: a Siri run may start the process with no scene. Each
  calls `IntentRunner` (`IntentRunner.swift`), which reads the credentials, calls `CoreClient` and returns a
  sentence (`Say.swift`). Exercise, end set, weight and done read `GET /sessions/current` first. Core answers 409
  for "no workout" and for its other conflicts alike, and its end set silently does nothing with no set open.
- `HistoryFeature` (`HistoryFeature.swift`) is `AppFeature`'s child for the History tab: `GET /sessions` (30, newest
  first, the open one marked live), `GET /sessions/{id}`, and the corrections (`PATCH`/`DELETE /sets/{id}`,
  `POST /sessions/{id}/sets`, `PATCH /exercise_blocks/{id}`). Each answers with the session's detail, which replaces
  what is shown; a 409 shows "Finish the set first."; the edit sheet's values and what they send are `SetEditor`.
  `HistoryDisplay` writes its text; `SetText` (`Format.swift`) writes every set ("40 m · 60 kg", "8 reps · +10 kg").
- `ProgressFeature` (`ProgressFeature.swift`) is `AppFeature`'s child for the Progress tab: the calendar of the days
  trained (`GET /progress/days`; a day opens History's detail, with its own `HistoryFeature` state) and the exercises
  (`GET /progress/exercises`, `/{slug}`) with their records, a chart and a guide, and the sets each muscle got in a
  week (`GET /progress/muscles`). Core works out the numbers; `ProgressDisplay`
  writes the text, lays out the months and picks the chart's dots (the line stops at a break of over 90 days).
- A manual exercise (`exercise.manual`) shows Start set; its sheet (`ManualSetSheet.swift`) has the weight, Start set,
  the timer with REC and End set, then the saved number with − / + and Done (`ManualEntry`, shared with the Watch: a
  PATCH only when the number changed).
- `SessionDisplay` (`SessionDisplay.swift`) works out the session screen's text from a snapshot. The views
  (`SessionView.swift`, `SetupView.swift`, `RootView.swift`, `Theme.swift`) only lay it out, after the Claude
  Design mockups.

Things core decides that the app follows:
- **The ± buttons send `source: "dashboard"`.** Core accepts only `dashboard`, `voice` and `watch` (api.py
  `WeightIn`, and a check constraint in the database). Siri sends `voice`.
- **Ending the workout from the app sends `reason: "app"`.** From Siri it sends `"voice"`, from the Watch `"watch"`.

### The Watch

`SpotterWatch` (the product, scheme and folder name; the Watch shows "Spotter") is a watchOS app embedded in the
iPhone app. It is a remote control for core's workout (Start, Crown weight, End set, exercise list, End workout) that
also runs the Apple Health workout for the whole session. It compiles some of the iPhone's files (`CoreClient`,
`CoreResponses`, `LiveState`, `Credentials`, `Exercise`, `Timestamp`, `Format`, `PhoneLink`), so both apps read core's
answers the same way.

- `WatchFeature` (`WatchFeature.swift`, `WatchFeature+Workout.swift`) is the one reducer. Its tests run in the iOS test
  bundle (`SpotterTests` compiles it too), so `tools/test` needs no watchOS test bundle. `WatchDisplay.swift` works out
  the main page's text and the Crown's step.
- **No WebSocket.** Apple's TN3135 allows `URLSessionWebSocketTask` on watchOS only to audio-streaming and VoIP apps.
  The Watch polls `GET /sessions/current` over plain HTTP: every 3 s while the app is active (wrist raised), every
  15 s while it is not, never without credentials. A running workout session keeps the app alive in the background.
  watchOS sends the requests over its own Wi-Fi or through the iPhone; the app does not choose. Every request sends
  `X-Spotter-Via: watch`, and weights and ends carry `source`/`reason: "watch"`.
- The exercise list is `Exercise.allCases` (no `GET /exercises`); `ExerciseTests` fails if the enum and the catalogue
  differ. The Crown's step comes from the live view's `exercise.category`. Its first turn on an unknown weight shows
  the start weight (20 kg barbell, 10 kg dumbbell), and a turn that lands within half a step of the shown weight
  leaves nothing pending.
- A manual exercise: the list names its measure ("Farmer's walk · m"); the main page shows Start set (a dialled weight
  is set first), then a timer from the set's `started_at` on core's clock with REC and End set, then the number core
  saved on the Crown (reps by 1, metres and seconds by 5) and Done, which sends `PATCH /sets/{id}` only for a new
  number and refreshes. A bodyweight exercise's Crown adds weight 1 kg at a time from nothing ("+5 kg").
- The Health workout follows the server session. When core has a session open and no Health workout runs, the next
  refresh starts one (catch-up), so opening the app on the wrist is enough. Its start date is the session's
  `started_at` when that is at most 5 minutes ago, else now. When a refresh shows no open session (Siri, the
  dashboard, core's 20 minute timeout), the Watch ends the Health workout at that refresh and saves it. The saved
  workout's metadata carries the session id, and the Watch sends its reference to core
  (`PUT /sessions/{id}/health-workout`), after the workout's whole heart-rate series
  (`PUT /sessions/{id}/heart-rate`): live readings can be lost. A network failure never stops or restarts the Health workout.
- **A Siri start** (the intent, after `POST /sessions` succeeds) calls `startWatchApp` (`WatchStarter.swift`), which
  launches the Watch app with the workout configuration (`WorkoutConfiguration.swift`, shared). The Watch starts the
  Health workout at once, without waiting for the server; the next refresh attaches it to the session. The intent
  waits at most 2 s (`WatchStarter.timeout`), so its spoken answer is never held up. This may fail from the HomePod
  with the phone locked; the answer is the same, and catch-up starts the workout when the Watch app opens.
- **End workout while core is unreachable or answers 503:** the Health workout is ended and saved locally, and the
  end and the workout's reference wait in the outbox (`Outbox.swift`, UserDefaults). They are sent once core answers:
  the end only if the session is still open, a reference core refuses for good (404, 409, 422) is dropped, one that
  fails with a 5xx or no answer is kept.
- **End it** is shown whenever a Health workout runs that cannot be ended through core (`canEndWorkoutLocally`): the
  idle page with no session owning it (Start was tapped while the gym was unreachable) or with its session over but
  the workout not yet finished, Connecting…, Reconnect, or no credentials.
  It ends and saves only the Health workout, queues no end for core, and the Watch will not start another workout
  for that session. Core's 20 minute timeout or Siri ends the gym session.
- Not handled: recovering a Health workout after the Watch app crashes (`handleActiveWorkoutRecovery`). The next
  catch-up starts a new one.
- Not handled: watchOS ending the Health workout itself (for example when another workout app starts one). Spotter
  isn't told, and keeps showing the workout running until the gym session ends.
- Known limit: ending a workout that is waiting for the gym just as the gym receives a Start sent again can leave a
  session open on the gym. The Watch then follows that session (and starts a new Health workout for it), so end it
  again from the session pages.
- **Credentials.** The iPhone sends `{server, token}` with WatchConnectivity's `updateApplicationContext` after setup
  succeeds, at every launch while a Watch app is installed, and, as an explicit empty `credentials` entry, on
  Disconnect (an empty dictionary is not reliable), which makes the Watch forget them. `PhoneLink.swift` has the
  message both sides read and the Keychain wrapper that hands off on every save and clear (`AppFeature` is unchanged);
  `PhoneLinkSender.swift` is the iPhone's WatchConnectivity side and `WatchLinkLive.swift` the Watch's. The Watch
  keeps them in its own Keychain. Delivery happens when the Watch app next runs, so only the iPhone app needs opening.
- **No platform names outside one file.** `WatchFeature` sees `HealthWorkoutClient` (start, finish, which returns a
  `HealthWorkoutRef` of `{provider, id}`); only `AppleHealthWorkouts.swift` imports HealthKit on the Watch, and it
  answers `apple_health` with the workout's UUID. (The iPhone's `WorkoutConfiguration.swift` imports it too, for
  `startWatchApp`.) Core stores the reference without knowing the platform: see "Writing another client" in
  `core/README.md`.

## The project file

`Spotter.xcodeproj/project.pbxproj` is **written by hand. Never open the project in Xcode**: Xcode rewrites the
whole file on save, reorders and re-IDs everything, and the diff becomes unreviewable.

Add a Swift file with `tools/pbx-add`:

    tools/pbx-add <NNNN> Spotter/Name.swift both      # compiled into the app and the tests
    tools/pbx-add <NNNN> Spotter/Name.swift app       # the app only (SwiftUI views, the intents)
    tools/pbx-add <NNNN> SpotterTests/NameTests.swift test

    tools/pbx-add <NNNN> SpotterWatch/Name.swift watch        # the Watch app only
    tools/pbx-add <NNNN> SpotterWatch/Name.swift watch,test   # the Watch app and the tests (plain Swift and TCA)
    tools/pbx-add --share <NNNN> Spotter/Name.swift watch     # a file already in the project, into one more target

The targets are `app`, `test` and `watch`, comma-separated; `both` is `app,test`. `NNNN` is the next free 4-hex-digit
number: `00NN` for `Spotter/`, `01NN` for `SpotterTests/`, `04NN` for `SpotterWatch/` (`040B` is
`WatchFeature+Workout.swift`). `--share` adds only the build files and Sources entries of a file that is already
there. The script adds:
- the `PBXFileReference` (`C2…NNNN`);
- a `PBXBuildFile` per target (`C1…NNNN` for the app, `D1…NNNN` for the tests, `E1…NNNN` for the Watch);
- the `PBXGroup` entry (the `SpotterWatch` group is `C4…05`);
- the id in each target's `PBXSourcesBuildPhase`.

A file name Xcode would quote (`WatchFeature+Workout.swift`, because of the `+`) is quoted the same way; unquoted it
broke the project.

The Watch's plumbing is added by hand, once: the target `C5…03`; its phases Sources `C3…06`, Frameworks `C3…07`,
Resources `C3…08`, and the iPhone's Embed Watch Content `C3…09`; the product `C2…0303`; `Info.plist` `C2…0204`; the
entitlements `C2…0205` (Watch) and `C2…0206` (iPhone); the assets `C2…0207`; the configuration list `C7…04` with
configurations `C8…07` and `C8…08`; the TCA product `C9…04`; the container proxy `CA…01` and target dependency
`CB…01`. Both apps have the HealthKit capability (their entitlements).

It checks that each anchor matches **exactly once** and that the ids are free, and otherwise writes nothing. The
ids differ by a character or two, and a substitution that hits two places gives a project that still parses but
builds the wrong file list.

`SpotterTests` is a host-less logic bundle: it launches no app. It compiles the files it tests directly, so those
files (`both`) never import SwiftUI. They import Foundation, Security and ComposableArchitecture, and
`ExerciseAppEnum.swift` imports AppIntents (it is compiled into the tests too). The Watch files in the tests
(`WatchFeature`, the clients' interfaces, `Outbox`, `WatchDisplay`) are the same, with no HealthKit or
WatchConnectivity; those two live in `AppleHealthWorkouts.swift` and `WatchLinkLive.swift`, Watch only.

## Your settings: `Local.xcconfig`

The repo is public, so no team id, bundle prefix, address or token is committed. `Spotter.xcconfig` (tracked) sets
placeholders that are enough for the simulator, then includes `Local.xcconfig` (gitignored) if it exists:

    cp Local.xcconfig.example Local.xcconfig    # then fill in DEVELOPMENT_TEAM and SPOTTER_BUNDLE_PREFIX

The bundle id is `$(SPOTTER_BUNDLE_PREFIX).spotter`, and the Watch app's `$(SPOTTER_BUNDLE_PREFIX).spotter.watchkitapp`;
without `Local.xcconfig` they are `local.example.spotter` and `local.example.spotter.watchkitapp`.

## Build and test

    tools/test                                          # every test, in the iOS 26.0 simulator
    tools/test -only-testing:SpotterTests/AppFeatureTests

**Every `xcodebuild` command needs `-skipMacroValidation`**, which the scripts pass. TCA's macros must be trusted
before use, interactively a one-time dialog that `xcodebuild` cannot answer. Without the flag the build fails with
`Macro "ComposableArchitectureMacros" … must be enabled before it can be used` (and the same for `CasePathsMacros`,
`DependenciesMacros`, `PerceptionMacros`, `SwiftNavigationMacros`).

`tools/test` also builds the embedded Watch app, since the iPhone app depends on it, so it proves the Watch-only
code compiles. To build only the Watch app:

    xcodebuild build -project Spotter.xcodeproj -scheme SpotterWatch -destination 'generic/platform=watchOS Simulator' \
      -derivedDataPath build -skipMacroValidation 2>&1 | tail -5

To look at it in the Watch simulator (the Watch's bundle id has your prefix; `xcodebuild -showBuildSettings -project
Spotter.xcodeproj -scheme SpotterWatch | grep PRODUCT_BUNDLE_IDENTIFIER` prints it):

    W="Apple Watch Series 11 (46mm)"
    xcodebuild build -project Spotter.xcodeproj -scheme SpotterWatch -destination "platform=watchOS Simulator,name=$W,OS=26.0" \
      -derivedDataPath build -skipMacroValidation | tail -2
    xcrun simctl boot "$W" || true
    xcrun simctl install "$W" build/Build/Products/Debug-watchsimulator/SpotterWatch.app
    xcrun simctl launch "$W" <your SPOTTER_BUNDLE_PREFIX>.spotter.watchkitapp
    xcrun simctl io "$W" screenshot watch.png
    xcrun simctl shutdown "$W"

The deployment target is iOS 26.0, so the simulator must run iOS 26.0 or later: `tools/test` uses
`iPhone 17 Pro, OS=26.0`. Set `SPOTTER_SIMULATOR` to use another destination. Builds go to `build/` (gitignored).

### Demo mode

Debug builds take `-demo setup|idle|set|resting|coaching|reconnecting` on the launch command line. That shows a screen with
sample data and no server, for checking the look against the mockups:

    xcrun simctl install booted build/Build/Products/Debug-iphonesimulator/Spotter.app
    xcrun simctl launch booted local.example.spotter -demo resting
    xcrun simctl io booted screenshot resting.png

`-demo coaching` is dumbbell rows between sets with cues and a last-set summary (form feedback).

## Device

    tools/install <device>

It:
1. builds Debug for `generic/platform=iOS`, with `-allowProvisioningUpdates` and the team from `Local.xcconfig`;
2. installs with `xcrun devicectl device install app`.

Automatic signing registers what it needs. A signing problem shows up as a **signing** error, separate from a build
error, and the fix is on the Apple account.

The phone needs Developer Mode on (Settings → Privacy & Security → Developer Mode) and must trust the Mac before
the first install.

**Two identifiers.** `xcrun devicectl list devices` prints a CoreDevice **identifier**; `devicectl` takes that, or
the device's name. xcodebuild's `-destination id=` wants the hardware **UDID** instead, the one `xcodebuild` lists
under "Available destinations". The CoreDevice identifier there fails with "no available devices matched the
request". `tools/install` builds for the generic destination, so it never needs the UDID.

**The Watch.** `tools/install` installs the iPhone app with the Watch app embedded. Then, on the iPhone, open the Watch
app → My Watch → Available Apps, and tap Install next to Spotter (or turn on Automatic App Install there). The Watch
app asks for Health access the first time it runs: share workouts, read heart rate and active energy. Credentials
reach it from the iPhone app (opened once, after setup) with no pairing step of its own.

Both apps have the HealthKit capability. On the first install with automatic signing, `-allowProvisioningUpdates`
lets Xcode add HealthKit to the two App IDs; if the build fails with a signing error that names HealthKit or a
provisioning profile, enable HealthKit on both identifiers on the Apple account and run it again.

Installing works with the phone locked; launching (`devicectl device process launch`) needs it unlocked.

A TestFlight lane (fastlane) comes in a later stage.

## The garage checklist

`CHECKLIST.md`: one pass with the phone, the HomePod and the box, before the stage counts as done.
