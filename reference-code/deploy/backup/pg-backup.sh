#!/bin/sh
# Daily pg_dump of the gym database (spec §11): custom format (pg_restore), written to a temporary name and renamed,
# so a half-written dump never looks like a backup; dumps are mode 600 (umask 077). The dumps of the last
# BACKUP_KEEP_DAYS days are kept (a dump made BACKUP_KEEP_DAYS days ago goes, give or take half an hour of timing),
# and the oldest beyond BACKUP_MAX_TOTAL_MB in all are deleted (the newest is always kept). With less than
# BACKUP_MIN_FREE_MB free in BACKUP_DIR the dump is skipped and the log says so: the HDD is shared with the recordings.
#   pg-backup.sh          run forever, one dump a day at BACKUP_AT (UTC), and one at once whenever the newest dump is
#                         older than BACKUP_STALE_HOURS (the box was off at BACKUP_AT; a first start), retried at most
#                         every BACKUP_RETRY_MIN minutes
#   pg-backup.sh --once   one dump now (exit 1 if it failed or was skipped)
# Environment: PGHOST PGUSER PGPASSWORD PGDATABASE BACKUP_DIR BACKUP_AT BACKUP_KEEP_DAYS BACKUP_MIN_FREE_MB
#   BACKUP_MAX_TOTAL_MB BACKUP_STALE_HOURS BACKUP_RETRY_MIN
set -eu
umask 077
DIR=${BACKUP_DIR:-/backups}
AT=${BACKUP_AT:-03:30}
KEEP=${BACKUP_KEEP_DAYS:-14}
MIN_FREE_MB=${BACKUP_MIN_FREE_MB:-2048}
MAX_TOTAL_MB=${BACKUP_MAX_TOTAL_MB:-5120}
STALE_HOURS=${BACKUP_STALE_HOURS:-26}
RETRY_MIN=${BACKUP_RETRY_MIN:-60}
DB=${PGDATABASE:-gym}

free_mb() {
  df -Pk "$DIR" | awk 'NR == 2 {print int($4 / 1024)}'
}

prune() {
  # -mtime +N would keep a dump until it is N+1 whole days old; 30 minutes' slack for how long each dump took
  find "$DIR" -maxdepth 1 -type f -name "$DB-*.dump" -mmin +$((KEEP * 1440 - 30)) -print -exec rm -f {} \;
  find "$DIR" -maxdepth 1 -type f -name ".$DB-*.dump.tmp" -mmin +360 -exec rm -f {} \;  # left by a killed dump
  total=0
  newest=1
  # newest first; the names are ours (gym-<UTC stamp>.dump), without spaces
  for f in $(ls -1t "$DIR"/"$DB"-*.dump 2>/dev/null || true); do
    total=$((total + $(wc -c < "$f")))
    if [ "$newest" = 0 ] && [ "$total" -gt $((MAX_TOTAL_MB * 1048576)) ]; then
      echo "backup: removing $f: the dumps are over BACKUP_MAX_TOTAL_MB=$MAX_TOTAL_MB"
      rm -f "$f"
    fi
    newest=0
  done
}

backup() {
  if [ ! -d "$DIR" ] || [ ! -w "$DIR" ]; then
    echo "backup: failed: $DIR is not a directory uid $(id -u) can write" >&2
    return 1
  fi
  free=$(free_mb)
  if [ "$free" -lt "$MIN_FREE_MB" ]; then
    echo "backup: skipped: only $free MB free in $DIR (BACKUP_MIN_FREE_MB=$MIN_FREE_MB)" >&2
    return 1
  fi
  stamp=$(date -u +%Y%m%dT%H%M%SZ)
  tmp="$DIR/.$DB-$stamp.dump.tmp"
  out="$DIR/$DB-$stamp.dump"
  if pg_dump -Fc -f "$tmp" "$DB"; then
    mv "$tmp" "$out"
    echo "backup: wrote $out ($(du -h "$out" | cut -f1))"
  else
    rm -f "$tmp"
    echo "backup: pg_dump failed" >&2
    return 1
  fi
  prune
}

if [ "${1:-}" = "--once" ]; then
  backup
  exit 0
fi

stale() { # no dump younger than STALE_HOURS
  [ -z "$(find "$DIR" -maxdepth 1 -type f -name "$DB-*.dump" -mmin -$((STALE_HOURS * 60)) 2>/dev/null)" ]
}

run() { # one dump in a shell of its own: set -e holds in it (a function called as `f || ...` runs without it)
  sh "$0" --once || echo "backup: failed (see above)" >&2
}

# PID 1 in its container: stop at once on docker stop (sleep runs in the background so the trap fires right away)
trap 'exit 0' TERM INT
echo "backup: daily at $AT UTC into $DIR, keeping $KEEP days and at most $MAX_TOTAL_MB MB"
last=""
retry_at=0
while :; do
  if [ "$(date -u +%H:%M)" = "$AT" ] && [ "$last" != "$(date -u +%F)" ]; then
    last=$(date -u +%F)
    run
    retry_at=$(($(date +%s) + RETRY_MIN * 60))
  elif [ "$(date +%s)" -ge "$retry_at" ] && stale; then
    echo "backup: the newest dump is older than $STALE_HOURS h, or there is none (a missed $AT UTC run): one now"
    run
    retry_at=$(($(date +%s) + RETRY_MIN * 60))
  fi
  sleep 20 &
  wait $! || true
done
