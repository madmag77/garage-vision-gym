#!/bin/sh
# Copies the box's nightly database dumps (pg-backup.sh, kept 14 days on the box's HDD) and its camera calibrations
# off the box (Hevy import and backup spec, 2026-12-10, §7), for a Mac's launchd agent (mac-backup-agent.sh):
#
#   pull-backups.sh HOST DEST    HOST: the box's ssh host; DEST: a folder (made if missing), e.g. one iCloud Drive
#                                syncs. New dumps go to DEST/dumps, the calibration JSON files to DEST/calibration.
#   pull-backups.sh --prune DIR  only the retention below, on DIR (tests)
#
# Retention in DEST/dumps: the newest PULL_KEEP (30) dumps, plus the first dump of every month, kept forever. A dump
# is about 100 KB, so that is a few MB a year. Copied dumps keep their names (gym-YYYYMMDDTHHMMSSZ.dump: sorting by
# name is sorting by time) and are never overwritten. Restore: deploy/README.md, "Restoring a backup".
# Environment: PULL_KEEP PULL_REMOTE_BACKUPS PULL_REMOTE_CALIBRATION
set -eu
KEEP=${PULL_KEEP:-30}
REMOTE_BACKUPS=${PULL_REMOTE_BACKUPS:-/data/gym-app/backups}
REMOTE_CALIBRATION=${PULL_REMOTE_CALIBRATION:-/data/gym-app/calibration}

prune() {
  dir=$1
  names=$(ls -1 "$dir" | grep -E '^gym-[0-9]{8}T[0-9]{6}Z\.dump$' | sort || true)
  [ -n "$names" ] || return 0
  n=$(printf '%s\n' "$names" | wc -l | tr -d ' ')
  # oldest first: a month's first dump is kept forever, the newest KEEP always; the rest go
  printf '%s\n' "$names" | awk -v n="$n" -v keep="$KEEP" '
    { month = substr($0, 5, 6); first = !(month in seen); seen[month] = 1
      if (!first && NR <= n - keep) print }' |
  while read -r old; do
    echo "pull-backups: removing $old (older than the newest $KEEP, not a month's first)"
    rm -f "$dir/$old"
  done
}

if [ "${1:-}" = "--prune" ]; then
  prune "$2"
  exit 0
fi
if [ $# -ne 2 ]; then
  echo "usage: pull-backups.sh HOST DEST | pull-backups.sh --prune DIR" >&2
  exit 2
fi
host=$1
dest=$2
# readable by the group (another account on the Mac, in the same group, may mirror DEST to its iCloud Drive), by no
# one else: the dumps are a personal training log
umask 027
mkdir -p "$dest/dumps" "$dest/calibration"
rsync -a --ignore-existing --include='gym-*.dump' --exclude='*' "$host:$REMOTE_BACKUPS/" "$dest/dumps/"
rsync -a --include='*.json' --exclude='*' "$host:$REMOTE_CALIBRATION/" "$dest/calibration/"
chmod -R g+rX,o-rwx "$dest"  # the box's dumps are mode 600; macOS's rsync has no --chmod
prune "$dest/dumps"
newest=$(ls -1 "$dest/dumps" | grep -E '^gym-.*\.dump$' | sort | tail -1)
echo "pull-backups: $(date -u +%Y-%m-%dT%H:%M:%SZ) up to date; newest dump ${newest:-none}"
