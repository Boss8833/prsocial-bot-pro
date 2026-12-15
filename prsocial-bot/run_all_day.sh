#!/usr/bin/env bash
# all-day runner: keeps the bot working for the whole day.
#
# Every cycle starts a clean browser and restores the session from the
# cookies, so a crash or a dead session never stops the bot for good.
# Exit code 3 means another instance holds the lock of the state folder -
# in that case the cycle waits instead of fighting for the same profile.
cd "$(dirname "$0")" || exit 1
export PYTHONPATH="$PWD/src"
LOG="$PWD/state/all_day.log"
mkdir -p "$PWD/state"

if [ ! -f "$PWD/config.json" ] && [ -f "$PWD/config.example.json" ]; then
  cp "$PWD/config.example.json" "$PWD/config.json"
fi

# no time limit: the bot keeps working until it really has nothing to
# do.  It only comes back here when it crashes or when the session ends,
# and then it starts again at once.
while true; do
  echo "=== $(date -u '+%Y-%m-%d %H:%M:%S') cycle start (no time limit) ===" >> "$LOG"
  python3 -m prbot.cli --config config.json run \
      --max-duration-min 0 --max-tasks 0 --verify-timeout 150 >> "$LOG" 2>&1
  code=$?
  echo "=== $(date -u '+%Y-%m-%d %H:%M:%S') cycle end (exit $code) ===" >> "$LOG"
  if [ "$code" = "3" ]; then
    # another bot instance works on the same profile - wait for it
    sleep 20
  else
    sleep 5
  fi
done
