#!/usr/bin/env bash
# تجهيز سيرفر جديد لتشغيل البوت
set -euo pipefail
cd "$(dirname "$0")"

echo "== 1/4 python deps"
python3 -m pip install --upgrade pip >/dev/null 2>&1 || true
python3 -m pip install -r requirements.txt

echo "== 2/4 chromium"
if ! command -v chromium >/dev/null 2>&1 && ! command -v google-chrome >/dev/null 2>&1; then
  python3 -m playwright install chromium || true
fi
if ! command -v chromium >/dev/null 2>&1 && ! command -v google-chrome >/dev/null 2>&1; then
  (apt-get update -qq && apt-get install -y -qq chromium || chromium-browser) || true
fi

echo "== 3/4 config"
if [ ! -f config.json ]; then
  cp config.example.json config.json
  echo "created config.json - عدّل بيانات الدخول"
fi

echo "== 4/4 doctor"
./run.sh doctor || true
echo ""
echo "تمام. بعد ما تملأ config.json:"
echo "  ./run.sh account   # حالة الحساب (الرصيد والتقييد)"
echo "  ./run.sh login     # تسجيل دخول وتخزين الجلسة"
echo "  ./run.sh resume    # اكمل أي مهمة معلّقة (started بدون تأكيد)"
echo "  ./run.sh run --max-tasks 20 --max-duration-min 60"
