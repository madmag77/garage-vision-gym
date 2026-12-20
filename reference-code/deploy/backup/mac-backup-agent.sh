#!/bin/sh
# Installs the off-box backup's jobs on a Mac (Hevy import and backup spec, 2026-12-10, §7). Run in the account that
# should own the job.
#
#   mac-backup-agent.sh pull HOST DEST   every hour, pull-backups.sh HOST DEST: copy the box's new dumps and its
#                                        calibrations to DEST. A cron job (crontab), so it works in an account nobody
#                                        logs in to on screen, where launchd has no agents; a pull with nothing new
#                                        copies nothing.
#   mac-backup-agent.sh mirror SRC DEST  at login and daily at 09:00 (a missed time runs when the Mac wakes), copy SRC
#                                        (a pulled folder) to DEST, e.g. into the logged-in account's iCloud Drive;
#                                        files deleted in SRC are deleted in DEST. A launchd agent: macOS may ask to
#                                        let it reach iCloud Drive.
#   mac-backup-agent.sh remove pull|mirror
#
# Logs: ~/Library/Logs/gym-app-backup-<kind>.log. Check: crontab -l (pull), launchctl list | grep gym-app (mirror).
set -eu
here=$(cd "$(dirname "$0")" && pwd)
kind=${2:-}
case "${1:-}" in
  pull) [ $# -eq 3 ] || { echo "usage: mac-backup-agent.sh pull HOST DEST" >&2; exit 2; } ;;
  mirror) [ $# -eq 3 ] || { echo "usage: mac-backup-agent.sh mirror SRC DEST" >&2; exit 2; } ;;
  remove) [ "$kind" = pull ] || [ "$kind" = mirror ] || { echo "usage: mac-backup-agent.sh remove pull|mirror" >&2; exit 2; } ;;
  *) echo "usage: mac-backup-agent.sh pull HOST DEST | mirror SRC DEST | remove pull|mirror" >&2; exit 2 ;;
esac
action=$1
[ "$action" = remove ] || kind=$action
label="dev.gym-app.backup-$kind"
plist="$HOME/Library/LaunchAgents/$label.plist"
log="$HOME/Library/Logs/gym-app-backup-$kind.log"
marker="# gym-app backup pull"
mkdir -p "$HOME/Library/Logs"

if [ "$kind" = pull ]; then
  (crontab -l 2>/dev/null || true) | grep -v "$marker" > "${TMPDIR:-/tmp}/gym-app-crontab.$$" || true
  if [ "$action" = remove ]; then
    crontab "${TMPDIR:-/tmp}/gym-app-crontab.$$"
    rm -f "${TMPDIR:-/tmp}/gym-app-crontab.$$"
    echo "removed the pull job"
    exit 0
  fi
  # a copy of the script outside the repo checkout, so moving or cleaning the checkout doesn't stop the backups
  copy="$HOME/Library/Application Support/gym-app/pull-backups.sh"
  mkdir -p "$(dirname "$copy")"
  cp "$here/pull-backups.sh" "$copy"
  echo "17 * * * * /bin/sh '$copy' '$2' '$3' >> '$log' 2>&1 $marker" >> "${TMPDIR:-/tmp}/gym-app-crontab.$$"
  crontab "${TMPDIR:-/tmp}/gym-app-crontab.$$"
  rm -f "${TMPDIR:-/tmp}/gym-app-crontab.$$"
  /bin/sh "$copy" "$2" "$3" >> "$log" 2>&1 && tail -1 "$log"
  echo "installed the pull job (hourly at :17); log: $log"
  exit 0
fi

launchctl bootout "gui/$(id -u)/$label" 2>/dev/null || true
if [ "$action" = remove ]; then
  rm -f "$plist"
  echo "removed $label"
  exit 0
fi
command="mkdir -p \"$3\" && rsync -rlt --delete \"$2/\" \"$3/\" && echo \"mirror: \$(date -u +%Y-%m-%dT%H:%M:%SZ) copied\""
mkdir -p "$HOME/Library/LaunchAgents"
escaped=$(printf '%s' "$command" | sed -e 's/&/\&amp;/g' -e 's/</\&lt;/g' -e 's/>/\&gt;/g')
cat > "$plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>$label</string>
  <key>ProgramArguments</key>
  <array><string>/bin/sh</string><string>-c</string><string>$escaped</string></array>
  <key>RunAtLoad</key><true/>
  <key>StartCalendarInterval</key><dict><key>Hour</key><integer>9</integer><key>Minute</key><integer>0</integer></dict>
  <key>StandardOutPath</key><string>$log</string>
  <key>StandardErrorPath</key><string>$log</string>
</dict>
</plist>
EOF
plutil -lint "$plist" >/dev/null
launchctl bootstrap "gui/$(id -u)" "$plist"
echo "installed $label; log: $log"
