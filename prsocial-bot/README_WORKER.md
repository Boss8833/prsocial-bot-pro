# ترقية بوت `Boss8833/prsocial-bot-pro` إلى PR.SOCIAL Worker API v1

تم تصميم هذه الملفات لتستبدل أتمتة متصفح `pr.social` القديمة باتصال مباشر عبر **PR.SOCIAL Public API v1** لضمان استمرار العمل 24/7 بأقل استهلاك للذاكرة (رام أقل بكثير على Render 512MB).

## الملفات المضافة
1. `src/prbot/worker_api.py` — عميل API كامل مع إعادة محاولة تلقائية، تتبّع `retry_after` والتهدئة لكل خدمة ولكل حساب، دعم الوضعين الدفعي والفردي، وتنقيح أسماء المستخدمين.
2. `src/prbot/worker_engine.py` — محرك التشغيل المستمر 24/7 الذي يستبدل `prsocial.py` مع:
   - الوضع التكيفي `auto` (دفعي للأسطول + فردي للحساب الواحد)
   - فحص `/health` و`redis` قبل كل دورة
   - تأكيد إنستغرام تلقائياً عبر `/accounts/confirm?post=1`
   - قراءة `/accounts/limits` قبل سحب الطلبات لتجنّب `account_limit`
   - إرسال `/report` أو `/check` ومعالجة `status: on_check`
   - استخدام `/ignore` للأخطاء المؤقتة و`/cancel` للروابط المعطلة أو الخاصة فقط
   - إيقاف آمن عند `SIGTERM`/`SIGINT` وكتابة `status.json` بشكل ذري
3. `run_worker.py` — نقطة تشغيل جاهزة متوافقة مع وحدات `browser.py`, `instagram.py`, `ledger.py`, `notify.py` الموجودة مسبقاً في المستودع.
4. `config.worker.example.json` — قالب إعدادات منخفض الذاكرة (`single_tab: true`).

## خطوات التفعيل داخل `prsocial-bot/`
1. انسخ الملفات الأربعة إلى نفس المسارات داخل مجلد `prsocial-bot/` في مستودعك.
2. انسخ `config.worker.example.json` إلى `config.worker.json` وأضف أسماء حساباتك.
3. أضف متغيرات البيئة التالية في Render أو الخادم:
   - `PR_SOCIAL_API_KEY` (مفتاحك الذي يبدأ بـ `prsa_` — لا تكتبه داخل الكود أبداً)
   - `TELEGRAM_TOKEN` و`TELEGRAM_CHAT_ID` (اختياري للتنبيهات)
4. شغّل البوت:
   ```bash
   python run_worker.py --config config.worker.json --mode auto
   ```
   أو للاختبار لدورة واحدة:
   ```bash
   python run_worker.py --config config.worker.json --mode auto --once
   ```

**لا يتطلب تثبيت أي مكتبات إضافية:** يعتمد فقط على `requests` و`playwright` الموجودين بالفعل في `requirements.txt`.
