# gym-app Raspberry Pi

The Pi 4 drives the front camera (Camera Module 3 Wide) and the wall display. It runs:

- `gym-capture`: `python3 -m gymcapture` streams the camera to vision-live on the GPU box. It connects to
  `BOX_IP:5800` and runs the camera only while connected, so when vision-live is off the camera is off.
  Each H.264 frame carries its sensor time on the Pi's clock, which chrony keeps within a millisecond or two of the
  box's. Wire format: `gymcapture/wire.py` (an identical copy is in `vision/src/gymvision/live/wire.py`).
- `gym-kiosk`: Chromium in the `cage` Wayland compositor on the HDMI display, showing core's dashboard
  (`http://BOX_IP:8090/#token=...`; `/etc/gym-app/kiosk.env` is mode 600 because the URL carries the API token).
  Without it, a local placeholder clock that redraws once a minute.
  The URL never goes on Chromium's command line, which `ps aux` shows to every user: `gym-kiosk` writes it into a
  launcher page, `/run/gym-kiosk/launcher.html` (mode 600, in a mode-700 directory on tmpfs, rewritten at every
  start), and Chromium opens that. The launcher says "Waiting for the gym server" and asks core's `/healthz` every
  3 s until core answers, then opens the dashboard: a Pi that boots before the box shows no browser error page.
  Check: `ps -eo args | grep -c '[t]oken='` prints 0.
- `gym-display`: `python3 -m gymcapture.display` puts the wall display to sleep while the gym is idle (see
  [Display sleep](#display-sleep)).
  With a Fire TV as the wall display instead ([`tv/README.md`](../tv/README.md)), the Pi has nothing on its HDMI,
  so these two services are switched off: `sudo systemctl disable --now gym-kiosk gym-display`. `provision.sh`
  switches them back on, so run that command again after it.
- `gym-health.timer`: every 5 minutes, temperature, throttling, chrony offset, services and disk to the journal.

## Provisioning

Starting point: Pi OS Lite 64-bit Trixie as cloud-init sets it up (hostname `gym-pi`, user `gym` with sudo, SSH key
from the Mac). From the Mac (`COPYFILE_DISABLE=1` keeps macOS tar from adding `._*` AppleDouble files, and
`--no-xattrs` from adding macOS extended attributes, which the Pi's tar warns about once per file):

```bash
COPYFILE_DISABLE=1 tar --no-xattrs -C pi -cf - --exclude .venv --exclude __pycache__ --exclude .pytest_cache --exclude .ruff_cache . \
  | ssh gym@gym-pi.local 'rm -rf ~/gym-app-pi && mkdir ~/gym-app-pi && tar -C ~/gym-app-pi -xf -'
ssh gym@gym-pi.local 'sudo ~/gym-app-pi/provision.sh --server-ip BOX_IP'
```

Run it again after any change in `pi/`. Your edits to `/etc/gym-app/capture.env`, `/etc/gym-app/kiosk.env` and
`/etc/gym-app/display.env` are kept; `/etc/gym-app/server.env` and the chrony source are rewritten from `--server-ip`.

`box` below is an ssh alias for the GPU box (a `Host box` entry in `~/.ssh/config`); `BOX_IP` is its LAN address.

The wall display shows core's dashboard once `/etc/gym-app/kiosk.env` holds its URL with the API token. Send the
token through pipes, so it never lands on a command line (where `sudo` would log it):

```bash
ssh box 'grep ^GYM_API_TOKEN= ~/gym-app/deploy/.env | cut -d= -f2' \
  | ssh gym@gym-pi.local 'read -r T && printf "GYM_KIOSK_URL=http://BOX_IP:8090/#token=%s\n" "$T" \
      | sudo sh -c "umask 077 && cat > /etc/gym-app/kiosk.env" && sudo systemctl restart gym-kiosk'
```

The box serves time: install chrony there and `box/chrony-gym-server.conf` as `/etc/chrony/conf.d/gym-server.conf`,
with `BOX_SUBNET` replaced by the box's LAN subnet (e.g. `sed "s|BOX_SUBNET|<subnet>|"`), and allow 123/udp and
5800/tcp from that subnet if the box has a firewall. The box is shared with other projects: change it only with its
owner's OK.

## Display sleep

To spare the LCD (image retention, backlight wear) and power, `gym-display` turns the HDMI output off once **both**
no workout session has been open (core's `/healthz` `state` is `idle`) **and** no mouse or keyboard input has come
for the idle timeout, 10 minutes by default. The monitor gets no signal and goes to standby. It comes back on at once
on any mouse or keyboard input, or within a few seconds when a session opens (started from the watch or by voice).
While a session is open the screen never sleeps, however long nobody touches the mouse; core ends a forgotten session
after 20 idle minutes, and the screen sleeps 10 minutes after that. When the box stops answering, its last answer
stands: a session keeps the screen on until core itself says `idle` (no answer since the service started counts as no
session), but for at most 30 minutes after its last "open" answer (core would have ended the session after 20 idle
minutes anyway), so a box switched off overnight mid-workout does not keep the screen lit until morning.

- **Timeout:** `GYM_DISPLAY_IDLE_S` in `/etc/gym-app/display.env` (seconds; `0` = never sleep), then
  `sudo systemctl restart gym-display`.
- **Waking:** move the mouse. A click on the dark screen also reaches the dashboard under it: the destructive
  buttons need a second click to confirm, but "Start workout" is one click, so a click to wake can start a workout
  (end it from the dashboard). Moving the mouse is the safe way to wake it.
- **How:** it reads every keyboard and pointer under `/dev/input` (the `input` group; it does not take them from
  the kiosk; key presses, motion and touches count, keyboard LED changes do not; the HDMI CEC inputs `vc4-hdmi-0/1`
  are left out, since the monitor can send them events by itself), asks core's `/healthz` every 3 s,
  and switches every output cage has with `wlr-randr --output NAME --off|--on` (cage 0.3.1 has
  wlr-output-management, not output power management). Once a minute it lists the outputs again and puts right any
  that came back on (cage restarted, a monitor plugged in). Core is `http://GYM_SERVER_IP:8090`, from
  `/etc/gym-app/server.env` (`--server-ip`); `GYM_CORE_URL` in `display.env` overrides it. The service never reads
  `kiosk.env`, which holds the token.
- **Faults:** wlr-randr failing (cage not up yet) is retried every few seconds without restarting the service. A
  service that keeps crashing is restarted after 5 s, then ever longer, up to every 5 minutes; `gym-health` reports
  it while it is not running. There is no start limit, so kiosk restarts (which restart it too) never leave it
  failed.
- **Logs:** `journalctl -u gym-display` has one line per on/off, per core state change and per input device.

## Operating

| What | Command (on the Pi) |
|---|---|
| Logs | `journalctl -u gym-capture -f` (the display: `-u gym-kiosk`, `-u gym-display`) |
| Health | `gym-health` or `journalctl -u gym-health` |
| Clock | `chronyc tracking` (Last offset), `chronyc sources` (the box, marked `*`) |
| Camera check | `sudo systemctl stop gym-capture; python3 -m gymcapture --selftest; sudo systemctl start gym-capture` |
| Camera settings | edit `/etc/gym-app/capture.env`, then `sudo systemctl restart gym-capture` |
| Cameras seen | `rpicam-hello --list-cameras` |
| Display sleep | edit `GYM_DISPLAY_IDLE_S` in `/etc/gym-app/display.env`, then `sudo systemctl restart gym-display` |
| Outputs | `sudo -u gym XDG_RUNTIME_DIR=/run/user/$(id -u gym) WAYLAND_DISPLAY=wayland-0 wlr-randr` |

`--selftest` runs the camera for 3 s without a server and reports fps, keyframe interval, bitrate and how long
after its sensor timestamp each frame was ready (must be 0-150 ms; a negative age means the clock mapping is wrong).
