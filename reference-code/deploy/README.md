# Deploying gym-app on the GPU box

Four containers from `compose.yaml`:

| Service | Image | What | Listens |
|---|---|---|---|
| `db` | `postgres:17-alpine` | Postgres 17, data in `/fast/gym-app/postgres` (NVMe, a plain directory) | `127.0.0.1:5433` |
| `core` | `gymcore:m3` (built from `core/Dockerfile`) | API, `WS /live`, the dashboard | `0.0.0.0:8090` (host network) |
| `vision` | `gymvision:m3` (built from `vision/Dockerfile`) | vision-live: cameras, counting, per-set clips | `127.0.0.1:8091` control, `0.0.0.0:5800` Pi link (without a front webcam) |
| `backup` | `postgres:17-alpine` | `pg_dump` daily at 03:30 UTC into `/data/gym-app/backups` (HDD), 14 days kept, 5 GB at most | – |

`gymvision:m3` is built from the same `vision/Dockerfile` as M2's `gymvision:m2` (the dependency layers are shared
unless `vision/uv.lock` changed); M2's image lacks M3's per-set clips, event token and loopback control, so it cannot
stand in for it.

Everything runs as the host user. Postgres's data directory is `/fast/gym-app/postgres` on the NVMe (small: hundreds
of MB over years); everything else lives under `/data/gym-app/` on the HDD (`recordings/`, `calibration/`, `cache/`,
`backups/`). All of it is plain bind-mounted directories, so `du -sh` shows what each takes; only the images use
Docker's own storage. Both disks are in this one box, so a Mac pulls a copy of the dumps off it ("Backups and restore").

The GPU is shared with training. `vision` runs one pose process per camera, and each caps ONNX Runtime's VRAM at
`GYM_VISION_GPU_MEM_GB` (default 1 GB; the balanced models use about 0.7 GB): vision's total is the cap times the
number of cameras, 2 GB for two, plus each process's CUDA context.

## First time

```bash
mkdir -p /data/gym-app/recordings /data/gym-app/calibration /data/gym-app/cache /data/gym-app/backups
install -d -m 700 /fast/gym-app /fast/gym-app/postgres   # if /fast is not yours: sudo install -d -o "$(id -u)" -g "$(id -g)" -m 700 ...
cd ~/gym-app/deploy && cp .env.example .env && chmod 600 .env   # then fill it in
docker compose config -q                                         # checks .env
docker compose build
docker compose up -d
docker compose ps; curl -s localhost:8090/healthz
```

Without cameras (simulated garage): `docker compose -f compose.yaml -f compose.sim.yaml up -d` (Compose 2.24 or
newer: the override uses `!reset`).

## The wall display

The wall display can be either a Fire TV running Fully Kiosk or the Pi's HDMI kiosk below. The Fire TV setup, and
the optional `tv` service that sleeps and wakes it with the gym, are in [`tv/README.md`](../tv/README.md). Both
open the same URL with the token.

The Pi's kiosk opens `http://BOX_IP:8090/#token=<GYM_API_TOKEN>`: the token rides in the URL fragment, which the
browser never sends, and the page keeps it in its local storage. Write it into the Pi's `/etc/gym-app/kiosk.env`
(mode 600) through a pipe, so it never lands on a command line (see `pi/README.md`), then
`sudo systemctl restart gym-kiosk`. Chromium itself never gets the URL as an argument either: it opens a private
launcher page on the Pi that waits for core's `/healthz` and then goes to the dashboard, so a Pi that is up before
core shows "Waiting for the gym server" and switches over by itself.

## Everyday

```bash
docker compose logs -f core vision
docker compose restart vision
curl -s -H "Authorization: Bearer $TOKEN" localhost:8090/internal/latency   # capture -> dashboard latency
du -sh /fast/gym-app/postgres /data/gym-app/backups /data/gym-app/recordings
```

## Coaching cues

An exercise's cues and form targets (core's README, "Coaching") are written with the CLI inside the core container,
so the API token never goes on a command line. The JSON goes in on stdin (`-T`: no terminal):

```bash
docker compose exec -T core gymcore coaching set dumbbell_row < cues.json
docker compose exec -T core gymcore coaching show                # every exercise's current version
docker compose exec -T core gymcore coaching show dumbbell_row
```

After the first deploy of form feedback there is no coaching yet (the migration seeds nothing). Put in the first
record, for `dumbbell_row` (the form-feedback spec, section 3), with a heredoc so nothing but the JSON is typed.
Targets are optional and keyed by the exercise's check names in `exercises.yaml`; each replaces that check's aim:

```bash
docker compose exec -T core gymcore coaching set dumbbell_row <<'EOF'
{"cues": ["Shoulders level: no twist at the top", "Eyes 1 m ahead, flat back", "1 s up, squeeze, 2 s down",
          "Elbow to your back pocket"],
 "targets": {"lowering": 1.5},
 "source": "manual", "note": "form review of the last workout, set 3"}
EOF
```

**Rolling back.** Once migration `0002` is applied, an older core image does not start (the database is at a
revision it does not know). To go back: drop the `coaching` table and set `alembic_version` to `0001` with `psql`
inside the db container, then start the old image. The cues and targets are lost with the table.

```bash
docker compose stop core
docker compose exec db psql -U gym gym \
  -c 'DROP TABLE coaching;' -c "UPDATE alembic_version SET version_num = '0001';"
# then start the older core image
```

## After a reboot

Every service has `restart: unless-stopped`, so Docker starts all four again when the box boots (unless they were
stopped with `docker compose stop` before it). Docker starts them together, without Compose's `depends_on` order:
core exits until Postgres accepts connections, and Docker restarts it (with a growing delay) until it does. The
Pi's kiosk waits on its own: its launcher page polls core's `/healthz` and opens the dashboard once core answers.

Docker retries a container that *exits*, but not one that fails to *start*. Two things can stop one from starting:

- **A disk that did not mount.** The `/data` and `/fast` mounts never create their source (`create_host_path:
  false`), so with the HDD missing `vision` and `backup` fail to start (`Error ... bind source path does not exist`)
  rather than writing recordings into a root-owned `/data/gym-app` on the root disk; the same for `db` and `/fast`.
  Mount the disk, then `docker compose up -d`.
- **A webcam missing at boot.** `GYM_SIDE_DEVICE` and `GYM_FRONT_DEVICE` (`/dev/v4l/by-id/...` or `by-path/...`) are passed with `devices:`;
  if one is unplugged, or its USB device is not there yet when Docker starts the containers, `vision` fails
  to start (`error gathering device information while adding custom device`) and stays down: core and the
  dashboard run, and the dashboard shows "Vision offline" once a workout starts; nothing is counted. Plug the
  webcam in (`ls -l "$GYM_SIDE_DEVICE"` shows it), then `docker compose up -d vision`. A webcam that goes away
  while vision runs is different: vision keeps running, shows that camera as not ok and tries to reopen it
  every second; if it does not come back after being plugged in again (it may get a new device number, which the
  container was not given), `docker compose restart vision`.

`docker compose ps -a` shows a container that did not start as `Created` or `Exited`; `docker compose logs <service>`
or `docker inspect --format '{{.State.Error}}' gym-app-vision-1` says why.

## Backups and restore

Dumps go to `/data/gym-app/backups` (the HDD, a different disk from the database): one a day at 03:30 UTC, 14 days
kept, and at most 5 GB in all (the oldest go first; the newest is always kept). Each is mode 600. A missed 03:30 run
(the box was off) is made up as soon as the newest dump is more than 26 h old, retried at most once an hour. A dump is skipped, with a line in
`docker compose logs backup`, when the HDD has less than 2 GB free. `docker compose run --rm backup --once` makes one
now. To restore into a scratch database (the drill in the M3 plan, Task 33) or, after a disaster, into `gym`:

```bash
docker compose exec -T db createdb -U gym gym_restore_check
docker compose exec -T db pg_restore -U gym -d gym_restore_check --no-owner < /data/gym-app/backups/gym-<stamp>.dump
```

Restore drill: the newest dump restored into a throwaway Postgres with every session, set and rep of the
night it was made (22 sessions, 77 sets, 543 reps; migration 0006).

### Off the box (a Mac)

`backup/pull-backups.sh HOST DEST` copies new dumps from the box to `DEST/dumps` and the calibration JSON files to
`DEST/calibration`. It keeps the newest 30 dumps plus each month's first dump forever (a dump is about 100 KB).
`backup/mac-backup-agent.sh` installs it:

- `pull HOST DEST`: an hourly cron job in the Mac account with ssh access to the box. Cron works in an account nobody
  logs in to on screen; launchd agents don't.
- `mirror SRC DEST`: a launchd agent in the logged-in account that copies SRC into its iCloud Drive at login and daily.

Example: `pull box SHARED` in the ssh account, where SHARED is a folder in the Mac's Shared folder with group `staff`
(`chgrp staff`), so the other account can read it; then `mirror SHARED "$HOME/Library/Mobile
Documents/com~apple~CloudDocs/Spotter backups"` in the iCloud account. Logs: `~/Library/Logs/gym-app-backup-*.log`.

To restore a pulled dump after losing the box: copy it to the new box and restore it as above, into `gym` once
`docker compose up -d db` has created an empty database (then `docker compose run --rm core gymcore migrate`).
