#!/usr/bin/env bash
# يشغّل البوت في الواجهة لمدة N دقيقة (من داخل جلسة الجدولة).
#
# العمليات اللي بتبدأها أي جلسة بتتقتل لما الجلسة تخلص، فالبوت لازم
# يشتغل جوه جلسة الجدولة نفسها مش كـprocess منفصل في الخلفية.
cd /workspace/prsocial-bot || exit 1
export PYTHONPATH="$PWD/src"
MIN="${1:-8}"

# أي نسخة منفصلة شغالة لازم تتوقف الأول: العمليات اللي بتبدأها الجلسة
# بتتقتل مع الجلسة، والنسخة دي هي اللي هتشتغل جوه جلسة الجدولة.
./run_detached.sh stop >/dev/null 2>&1 || true
pkill -f 'prbot[.]cli' >/dev/null 2>&1 || true
sleep 3
pkill -f 'chrome-linux64/chrome' >/dev/null 2>&1 || true
sleep 1
rm -f state/browser/SingletonLock
# the bot itself has NO time limit: it keeps working until the platform
# stops the job (or the session ends).  The window is only how long the
# job of this turn lives, not a limit of the bot.
python3 -m prbot.cli --config config.json run \
    --max-duration-min 0 --max-tasks 0 --verify-timeout 150
code=$?
tasks=$(grep -c "'verify my follow' pressed" state/all_day.log 2>/dev/null)
state=$(python3 -c "import json;d=json.load(open('state/status.json',encoding='utf-8'));print('%s | done=%s | earned=%s | %s' % (d.get('state'),d.get('done'),d.get('earned'),d.get('reason') or ''))" 2>/dev/null || echo "no status file")
echo "window of ${MIN} min finished (exit $code, total confirms: $tasks) | $state"
