#!/usr/bin/env bash
# Provision the gym-app Raspberry Pi 4: front-camera capture service, chrony client of the GPU box, kiosk display
# (which sleeps while the gym is idle), health check. Starting state: Pi OS Lite 64-bit Trixie as cloud-init left
# it (user gym, key-only SSH, NetworkManager); this script never touches users, SSH, locale or networking. Safe to
# run again.
#
# Usage: sudo ./provision.sh --server-ip BOX_IP [--kiosk-url URL] [--user gym]
set -euo pipefail

SERVER_IP=""
KIOSK_URL=""
GYM_USER="gym"
while [[ $# -gt 0 ]]; do
  case "$1" in
    --server-ip) SERVER_IP="${2:-}"; shift 2 ;;
    --kiosk-url) KIOSK_URL="${2:-}"; shift 2 ;;
    --user) GYM_USER="${2:-}"; shift 2 ;;
    -h|--help) sed -n '2,7p' "$0"; exit 0 ;;
    *) echo "unknown argument: $1" >&2; exit 2 ;;
  esac
done
[[ -n "$SERVER_IP" ]] || { echo "usage: sudo $0 --server-ip BOX_IP [--kiosk-url URL]" >&2; exit 2; }
[[ $EUID -eq 0 ]] || { echo "run with sudo" >&2; exit 2; }
id "$GYM_USER" >/dev/null 2>&1 || { echo "user $GYM_USER does not exist (cloud-init creates it)" >&2; exit 2; }

HERE="$(cd "$(dirname "$0")" && pwd)"
APP=/opt/gym-app
step() { echo "== $*"; }
render() { # render SRC DST MODE: copy with @USER@ / @SERVER_IP@ filled in
  sed -e "s/@USER@/$GYM_USER/g" -e "s/@SERVER_IP@/$SERVER_IP/g" "$1" > "$2.tmp"
  chmod "$3" "$2.tmp"
  mv "$2.tmp" "$2"
}

# shellcheck disable=SC1091
. /etc/os-release
[[ "${VERSION_CODENAME:-}" == trixie ]] || echo "warning: written for trixie, this is ${VERSION_CODENAME:-unknown}" >&2

step "packages"
export DEBIAN_FRONTEND=noninteractive
apt-get update -q
# --no-install-recommends keeps Picamera2's GUI preview stack (Qt) off a Lite system. chrony replaces
# systemd-timesyncd (apt removes it). On Trixie the browser is `chromium` (`chromium-browser` is a Debian 12 name).
# wlr-randr turns cage's outputs off and on for the display sleep (cage 0.3.1 has no output power management).
apt-get install -y -q --no-install-recommends \
  python3-picamera2 python3-av rpicam-apps-lite chrony cage chromium fonts-dejavu-core v4l-utils wlr-randr
usermod -aG video,render,input "$GYM_USER"

step "code -> $APP"
install -d -m 755 "$APP" "$APP/pi" "$APP/pi/gymcapture" "$APP/kiosk"
install -m 644 "$HERE"/gymcapture/*.py "$APP/pi/gymcapture/"
install -m 644 "$HERE/files/kiosk/index.html" "$APP/kiosk/index.html"
install -m 755 "$HERE/files/gym-kiosk" /usr/local/bin/gym-kiosk
install -m 755 "$HERE/files/gym-health" /usr/local/bin/gym-health

step "settings in /etc/gym-app (capture.env, kiosk.env and display.env are kept once edited; kiosk.env is private)"
install -d -m 755 /etc/gym-app
printf 'GYM_SERVER=%s:5800\nGYM_SERVER_IP=%s\n' "$SERVER_IP" "$SERVER_IP" > /etc/gym-app/server.env
[[ -f /etc/gym-app/capture.env ]] || install -m 644 "$HERE/files/capture.env.example" /etc/gym-app/capture.env
[[ -f /etc/gym-app/kiosk.env ]] || install -m 600 "$HERE/files/kiosk.env.example" /etc/gym-app/kiosk.env
[[ -f /etc/gym-app/display.env ]] || install -m 644 "$HERE/files/display.env.example" /etc/gym-app/display.env
if [[ -n "$KIOSK_URL" ]]; then (umask 077 && printf 'GYM_KIOSK_URL=%s\n' "$KIOSK_URL" > /etc/gym-app/kiosk.env); fi
chmod 600 /etc/gym-app/kiosk.env  # it holds the dashboard's API token; systemd reads it as root

step "chrony: prefer the box"
install -d -m 755 /etc/chrony/conf.d
printf '# gym-app: the GPU box is the time server (pi/README.md)\nserver %s iburst minpoll 4 maxpoll 6 prefer\n' \
  "$SERVER_IP" > /etc/chrony/conf.d/gym.conf
grep -q '^confdir /etc/chrony/conf.d' /etc/chrony/chrony.conf \
  || echo 'confdir /etc/chrony/conf.d' >> /etc/chrony/chrony.conf
systemctl enable chrony
systemctl restart chrony

step "journal: persistent, at most 200 MB"
install -d -m 755 /etc/systemd/journald.conf.d
install -m 644 "$HERE/files/journald-gym.conf" /etc/systemd/journald.conf.d/gym.conf
systemctl restart systemd-journald

step "services"
render "$HERE/files/gym-capture.service" /etc/systemd/system/gym-capture.service 644
render "$HERE/files/gym-kiosk.service" /etc/systemd/system/gym-kiosk.service 644
render "$HERE/files/gym-display.service" /etc/systemd/system/gym-display.service 644
install -m 644 "$HERE/files/gym-health.service" /etc/systemd/system/gym-health.service
install -m 644 "$HERE/files/gym-health.timer" /etc/systemd/system/gym-health.timer
systemctl daemon-reload
systemctl disable --now getty@tty1.service  # the kiosk owns tty1; SSH is the way in
systemctl enable gym-capture.service gym-kiosk.service gym-display.service gym-health.timer
systemctl restart gym-capture.service gym-kiosk.service gym-display.service
systemctl start gym-health.timer

step "done"
echo "check: systemctl status gym-capture gym-kiosk gym-display; chronyc tracking; gym-health"
