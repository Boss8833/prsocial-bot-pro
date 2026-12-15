#!/usr/bin/env bash
# keepalive: يتأكد إن بوت PR.SOCIAL شغال، وإنه بيتقدم فعلاً.
#
# بيستخدمه supervisor خارج الجلسة (cron) لأن العمليات اللي بتبدأها الجلسة
# بتتقتل لما الجلسة تنام.
cd "$(dirname "$0")" || exit 1
LOG="state/all_day.log"
STUCK_SEC=900        # 15 دقيقة بدون أي مهمة = البوت واقف

alive() {
  pgrep -f 'run_all_day.sh' >/dev/null 2>&1
}

last_progress() {
  grep -E "'verify my follow' pressed|start button clicked|trying the next task" "$LOG" 2>/dev/null | tail -1
}

if alive; then
  line="$(last_progress)"
  ts="$(echo "$line" | awk '{print $1}')"
  if [ -n "$ts" ]; then
    age=$(( $(date -u +%s) - $(date -u -d "$ts" +%s 2>/dev/null || echo 0) ))
    if [ "$age" -gt "$STUCK_SEC" ]; then
      echo "stuck: the last progress was ${age}s ago - restarting"
      ./run_detached.sh stop >/dev/null 2>&1
      pkill -f 'prbot[.]cli' 2>/dev/null
      sleep 4
      pkill -f 'chrome-linux64/chrome|chrome-headless-shell' 2>/dev/null
      rm -f state/browser/SingletonLock
      ./run_detached.sh start
      sleep 45
      if alive; then
        echo "restarted and running"
      else
        echo "restart failed"
      fi
      exit 0
    fi
    echo "running and working (last progress ${age}s ago)"
  else
    echo "running (no progress line yet)"
  fi
  exit 0
fi

echo "not running - starting"
rm -f state/browser/SingletonLock
./run_detached.sh start
sleep 45
if alive; then
  echo "started and running"
else
  echo "start failed"
  exit 1
fi
