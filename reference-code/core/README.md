# core (`gymcore`)

The gym-app server: the workout state machine, Postgres, the REST API and `WS /live`, and the host of the wall
dashboard. Design: `docs/superpowers/specs/2026-11-16-gym-app-design.md` §3–§9; plan:
`docs/superpowers/plans/2026-11-17-m3-core-dashboard.md`.

## Run the tests (Mac)

```bash
podman machine start          # once per boot; the database tests start a throwaway postgres:17-alpine
podman pull docker.io/library/postgres:17-alpine   # once, so no test waits for the download
cd core && uv run pytest -q && uv run ruff check .
```

Without docker or podman the database tests are skipped. `GYM_TEST_DATABASE_URL=postgresql://user:pass@host:port/postgres`
uses an existing server instead (the tests create and drop their own database on it).

## Settings (environment)

| Variable | Default | |
|---|---|---|
| `GYM_DATABASE_URL` | required | `postgresql+asyncpg://gym:PASSWORD@127.0.0.1:5433/gym` |
| `GYM_API_TOKEN` | required | ≥ 32 characters; `gymcore token` makes one |
| `GYM_VISION_URL` | `http://127.0.0.1:8091` | vision-live's control server |
| `GYM_HOST`, `GYM_PORT` | `0.0.0.0`, `8090` | |
| `GYM_EXERCISES_FILE` | vision's `exercises.yaml` | |
| `GYM_DASHBOARD_DIR` | `dashboard/dist` if built | served at `/` |
| `GYM_SET_GAP_S`, `GYM_SWITCH_GAP_S`, `GYM_GRACE_S`, `GYM_IDLE_TIMEOUT_S`, `GYM_PRE_ROLL_S`, `GYM_POST_ROLL_S` | 8, 30, 12, 1200, 5, 2 | keep the first two equal to vision's `LiveConfig` |

## Commands

```bash
gymcore serve --migrate          # migrate, then serve on GYM_HOST:GYM_PORT
gymcore migrate
gymcore token
gymcore coaching set <slug> < record.json   # a new version of an exercise's cues and targets (JSON on stdin)
gymcore coaching show [<slug>]              # the current versions, as JSON
```

## API

Every endpoint but `/healthz` and the dashboard's files needs `Authorization: Bearer $GYM_API_TOKEN`; the plan's
Task 17 table lists them. `WS /live`: send `{"type": "auth", "token": "..."}` first; then you get
`{"type": "state", "state": {...}}` on every change and binary preview frames (`0x01` side / `0x02` front + JPEG) for
the cameras you ask for with `{"type": "preview", "cameras": ["side"]}`.

```bash
T=...; curl -s -X POST -H "Authorization: Bearer $T" localhost:8090/sessions
curl -s -X POST -H "Authorization: Bearer $T" -H 'Content-Type: application/json' \
  -d '{"slug": "squat"}' localhost:8090/sessions/current/exercise
```

### Writing another client

A client on another platform (Wear OS with Health Connect, Google Assistant, Garmin) needs no core change. The Apple
Watch app uses only this:

- `GET /sessions/current` (the live view), `POST /sessions` (201 new, 200 the one already open),
  `POST /sessions/current/weight` `{kg, source}`, `/exercise` `{slug}`, `/set/end` and `/end` `{reason}`.
- Core names roles, not products. `source` (weights) is `dashboard`, `voice` or `watch`; `reason` (ending) is `app`,
  `voice`, `watch` or `dashboard`. Pick the one that fits (a wrist device sends `watch`, an assistant `voice`).
- `X-Spotter-Via` is a free-form header (cut to 20 characters), logged when an exercise is chosen, so the log says
  which client chose it (the iPhone's Siri commands send `siri`, the Watch `watch`). Send your own name.
- `GET /progress/days`, `/progress/exercises` and `/progress/exercises/{slug}`: the days trained, the exercises done,
  and one exercise's numbers by workout with its records (progress.py). `/progress/muscles`: every workout's sets
  by exercise, without warm-ups, and each exercise's main and helping muscles (guides.py; the data is Free Exercise DB's).
- `PUT /sessions/{id}/heart-rate` `{"readings": [{"bpm", "t"}]}`: a workout's whole heart-rate series, sent after it; the
  sets' three numbers are worked out again, and a set without a reading keeps its own.
- `PUT /sessions/{id}/health-workout` `{"provider": "...", "id": "..."}` links the workout your platform saved to the
  session, usually after it ended. `provider` is a slug of your choosing, `^[a-z][a-z0-9_]{0,31}$` (core keeps no
  list: `apple_health` from the Watch, `health_connect` for a Wear OS client). `id` is the platform's id as a string,
  1-128 characters, no control characters, not only whitespace. Once per session: the same workout again answers 200;
  a different one answers 409, because a link is permanent and fixed only in the database; an unknown session is 404.
  `GET /sessions/{id}` returns `health_workout` as `{provider, id}`, or `null`.

On the Watch, only `ios/SpotterWatch/AppleHealthWorkouts.swift` imports HealthKit; the rest sees the interface
`HealthWorkoutClient`, which returns a `HealthWorkoutRef` (`{provider, id}`).

### Coaching (form feedback)

Each exercise can have up to 4 cues (1-60 characters each) and targets, kept as append-only versions in the
`coaching` table (the newest is current). An exercise's form checks are declared in vision's `exercises.yaml`
(`checks`: label, unit, aim, missed phrase); a target maps a check's name to a number that replaces its YAML aim, in
the same direction, e.g. `{"lowering": 2}`. Targets are optional: without one a check keeps its YAML aim. A target
that is not a check of the exercise, or is out of its range (a time more than 0 s, an angle 0-180°), is refused with
a 422 that says so (a stored one that is not a check, from an older record, is ignored with a warning). `source` is `manual` (the default) or `analysis` (M5). Unknown keys are
refused with a 422 that names them.

```bash
curl -s -H "Authorization: Bearer $T" localhost:8090/coaching                       # {slug: current version}
curl -s -H "Authorization: Bearer $T" localhost:8090/coaching/dumbbell_row          # 404 if none
curl -s -H "Authorization: Bearer $T" localhost:8090/coaching/dumbbell_row/history  # newest first
curl -s -X PUT -H "Authorization: Bearer $T" -H 'Content-Type: application/json' \
  -d '{"cues": ["Flat back"], "targets": {"lowering": 1.5}, "note": "why"}' localhost:8090/coaching/dumbbell_row
```

The workout reads an exercise's coaching when the exercise is chosen, so a new version applies from the next change
of exercise. A version with no cues and no targets clears it. Each rep's `metrics` (in the `reps` table) hold the
value vision measured for each check, by name, and `form`, the checks it missed (at the aim is on target). The live
view carries `coaching` (`{cues, targets}`) for the current exercise, and, for an exercise with checks, `last_set`
while no set is open: per check its median over the set's full reps (rounded half away from zero to the check's
`digits`), its aim and how many reps missed it of how many were measured, plus a headline.

`gymcore coaching` exits 0 when done, 1 when `show <slug>` finds no record, 2 for bad input (unknown exercise, invalid
JSON or record, a target that is not a check or is out of range, stdin that is not UTF-8) and 3 when the database is unavailable. While the database is offline the
coaching routes answer 503, and 500 when Postgres refuses the work.

## How a workout works

Commands and vision events go into `Workout` (pure, `workout.py`), which returns effects; `Core` (`service.py`)
saves the database effects in one transaction, queues vision commands on the `VisionLink` in order, and pushes the
new state to every WebSocket client. A set opens at the first rep, closes on vision's `set_idle`, End set, an
exercise change, the end of the workout, or 20 s after the last rep (42 s while only one arm of a per-side set is
done; long enough for a slow rep vision is still watching); a set of only partial reps is dropped and its weight goes
to the next set. A rep event vision resends is counted once. Sets are numbered per exercise across the day, and
auto-filled weights follow the same numbers until a weight is given today (by voice, the watch or the dashboard): from
then on every later set of that exercise repeats the last one given. Each set is recorded from 5 s before its first rep to 2 s after its last
(vision writes the clips under `/data/gym-app/recordings/<session>/<set>/`). Core learns vision's mode from its first
`/health` answer and only sends a mode vision is not in, so restarting core mid-set does not disturb vision.
If vision restarts mid-set, its `mode` event (sent once its cameras are up) makes core send the open set's
`record_start` again; vision records the rest of the set as the clip's next part and reports it with `part: 2`
(3, ...) in the `recording` event (optional, default 1). Core stores one `recordings` row per set, camera and part,
and `GET /sessions/{id}` lists each set's `recordings` by camera, then part, each with its `part`.

When a save fails nothing changes: each step runs on a copy of the workout that is kept only once its changes are saved,
and the workout is read back from Postgres. If that fails too, core answers commands and vision events with a 503 (and
shows `db_ok: false` in the state) until it can read the workout back, which it tries at most once every 5 s.

A 500 means Postgres refused this command's or event's own change, or its own read (the exercise's last session when one
is chosen, the last ended session when "end" finds no workout open), with a constraint, bad data or a bug, and core's
state matches Postgres; vision retries such an event 5 times, then drops it with an error (except a `mode` event), and
core's vision warning says how many it dropped. Anything else that blocks a command or event is a 503: nothing was
tried, or core's state is unknown, so retry later. Vision resends an event answered 503 for as long as that lasts, so no
rep is lost or counted twice. A 503 is either an outage (Postgres refused the connection, closed it, or did not answer
in time: `service.database_offline`) or core unable to try at all: the read-back failed, or Postgres refuses the save
that ends a session whose timeout is due, which must come first (tried again at most once every 5 s, with a 503 at once
in between). The state's `db_problem` says which, and so does the 503's body (the state's `db_problem` whenever it has
one): `"offline"` (the dashboard: "Database offline") when Postgres can't be reached, also when the read-back works but
the save failed with an outage (a full disk: every INSERT fails, every SELECT works) until a save works; `"refused"`
(the dashboard: "Database refused a save", and "Database not saving — nothing changed" for the command) when it is up
but refuses the read-back or the timed-out session's end. The last failure wins; `db_problem` is `null` while `db_ok` is
true.

Other lasting blocks show as the vision status's `warning`, from vision's `/health`: a token mismatch; events vision
dropped after core refused them, or from its full queue, for 10 minutes after the last; and vision's events stuck behind
one core does not take, once that has lasted 30 s (a `mode` event core keeps refusing, or any event while core answers
503 or not at all). A restarted vision (a new `boot_id`) counts from 0 again, and all its counts are new to core.
