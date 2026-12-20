#!/bin/sh
# Records a new exercise from both cameras, and reports how its signals move (vision/README.md, "Adding a new
# exercise"). Runs on the box, in this directory's compose project; from the Mac use tools/record-exercise.
#
#   deploy/record-exercise.sh record <name> [seconds]   (default 120) with no workout open
#   deploy/record-exercise.sh report <recording dir>
#
# record pauses the vision service (it holds the cameras), records with `gymvision record`
# in a one-off container of the same service (same device, user, network and camera settings), and always starts
# vision again: on success, on an error, on Ctrl-C and when the ssh session drops (SIGHUP). The recording goes to
# /data/gym-app/recordings/lab/<name>-<UTC time>/. Timing starts once both cameras deliver, after a 5 s countdown.
set -eu
cd "$(dirname "$0")"

usage() {
  echo "usage: $0 record <name> [seconds] | $0 report <recording dir>" >&2
  exit 2
}

env_value() { sed -n "s/^$1=//p" .env | tail -n 1; }

# A shell snippet, run inside the vision container, that sets $f to the flags of $GYM_VISION_ARGS whose names are
# given (with their values), split exactly as the service's entrypoint splits them: on spaces, globbing off.
pick() {
  printf '%s' 'set -f; f=""; set -- $GYM_VISION_ARGS; while [ $# -gt 0 ]; do case "$1" in'
  for flag in "$@"; do printf ' %s=*) f="$f $1"; shift;; %s) [ $# -ge 2 ] && f="$f $1 $2"; shift; [ $# -gt 0 ] && shift;;' "$flag" "$flag"; done
  printf '%s' ' *) shift;; esac; done; '
}

# Character sets spelled out: a range like a-z also takes capitals in some locales.
LOWER=abcdefghijklmnopqrstuvwxyz
DIGITS=0123456789
valid() { # $1 is made of the characters in $2 only (case matches the whole string, newlines included)
  case "$1" in '' | *[!$2]*) return 1 ;; esac
}

record() {
  name=$1
  seconds=$2
  valid "$name" "${LOWER}${DIGITS}_" && valid "${name%"${name#?}"}" "$LOWER" || { echo "name: a-z first, then a-z, 0-9 and _" >&2; exit 2; }
  valid "$seconds" "$DIGITS" || { echo "seconds: a whole number" >&2; exit 2; }
  port=$(env_value GYM_VISION_PORT)
  health=$(curl -fsS --max-time 3 "http://127.0.0.1:${port:-8091}/health" || true)
  if ! echo "$health" | grep -q '"mode": "off"'; then
    echo "vision is not idle (a workout is open, or vision is not running): end the workout first" >&2
    exit 1
  fi
  out="/data/gym-app/recordings/lab/$name-$(date -u +%Y%m%dT%H%M%SZ)"
  restart() {
    trap '' INT TERM HUP # a second Ctrl-C or the session dropping must not cut the restart short
    docker stop -t 15 gym-record >/dev/null 2>&1 || true # a dropped session: let the recording close its files
    docker rm -f gym-record >/dev/null 2>&1 || true
    docker compose start vision >/dev/null && echo "record-exercise: vision is running again"
  }
  docker rm -f gym-record >/dev/null 2>&1 || true # left over from a crash: it would block --name
  trap restart EXIT
  trap 'exit 130' INT TERM HUP

  echo "record-exercise: pausing vision"
  docker compose stop vision >/dev/null
  echo "record-exercise: $name for $seconds s once both cameras deliver (a Pi front camera takes a few seconds to connect)"
  docker compose run --rm --no-deps -T --name gym-record vision \
    "$(pick --side-rotate --front-rotate --side-controls --front-controls --side-size --front-size)"'front=listen:5800; [ -z "$GYM_FRONT_DEVICE" ] || front="v4l2:$GYM_FRONT_DEVICE"; exec gymvision record --side "v4l2:$GYM_SIDE_DEVICE" --front "$front" $f'" --seconds $seconds --wait-for-cameras 30 --countdown 5 -o $out"
  echo "record-exercise: saved $out"
  echo "record-exercise: next, $0 report $out"
}

report() {
  dir=$1
  case "$dir" in /data/gym-app/recordings/*) ;; *) echo "report: a recording under /data/gym-app/recordings" >&2; exit 2;; esac
  valid "$dir" "${LOWER}ABCDEFGHIJKLMNOPQRSTUVWXYZ${DIGITS}_./:-" || { echo "report: unexpected characters in the path" >&2; exit 2; }
  [ -d "$dir" ] || { echo "report: no directory $dir" >&2; exit 2; }
  # Its own container next to the live one: pose on the GPU, capped like vision's (GYM_VISION_GPU_MEM_GB).
  docker compose run --rm --no-deps -T vision "$(pick --side-spot --front-spot)exec gymvision lab-report $dir"' $f'
}

case "${1:-}" in
  record) [ $# -ge 2 ] && [ $# -le 3 ] || usage; record "$2" "${3:-120}" ;;
  report) [ $# -eq 2 ] || usage; report "$2" ;;
  *) usage ;;
esac
