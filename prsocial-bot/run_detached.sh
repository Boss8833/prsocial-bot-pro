#!/usr/bin/env bash
# تشغيل دائم للبوت: بيفضل شغال حتى لو الـSSH اتقفل أو الشاشة اتقفلت.
#
#   ./run_detached.sh          # يشغّل البوت في الخلفية
#   ./run_detached.sh stop     # يوقفه
#   ./run_detached.sh status   # بيقولك هو شغال ولا لأ
set -u
cd "$(dirname "$0")" || exit 1
PIDFILE="$PWD/state/bot.pid"
LOG="$PWD/state/all_day.log"
mkdir -p "$PWD/state"

is_runner() {
  # the pid can be reused by the system, so the command line has to match
  [ -n "${1:-}" ] || return 1
  kill -0 "$1" 2>/dev/null || return 1
  tr '\0' ' ' < "/proc/$1/cmdline" 2>/dev/null | grep -q 'run_all_day'
}

case "${1:-start}" in
  stop)
    if [ -f "$PIDFILE" ]; then
      kill -TERM "$(cat "$PIDFILE")" 2>/dev/null
      rm -f "$PIDFILE"
      echo "stopped"
    else
      echo "not running"
    fi
    ;;
  status)
    pid=""
    if [ -f "$PIDFILE" ] && is_runner "$(cat "$PIDFILE")"; then
      pid="$(cat "$PIDFILE")"
    else
      pid="$(pgrep -f 'run_all_day[.]sh' | head -1)"
    fi
    if [ -n "$pid" ]; then
      echo "running (pid $pid)"
    else
      echo "not running"
    fi
    tail -3 "$LOG" 2>/dev/null
    ;;
  start|*)
    if [ -f "$PIDFILE" ] && is_runner "$(cat "$PIDFILE")"; then
      echo "already running (pid $(cat "$PIDFILE"))"
      exit 0
    fi
    rm -f "$PIDFILE"
    if command -v tmux >/dev/null 2>&1; then
      # tmux بيعيش بعد ما الـSSH يتقفل
      tmux kill-session -t prbot 2>/dev/null || true
      tmux new-session -d -s prbot "./run_all_day.sh"
    else
      setsid nohup ./run_all_day.sh >> /dev/null 2>&1 < /dev/null &
    fi
    sleep 2
    pgrep -f 'run_all_day.sh' | head -1 > "$PIDFILE"
    echo "started (pid $(cat "$PIDFILE")) - اللوج: $LOG"
    ;;
esac
