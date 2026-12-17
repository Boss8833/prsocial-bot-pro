import { useMemo, useState } from "react";
import { Play, Square, RefreshCw, KeyRound, ShieldAlert, ArrowLeft, Copy, Check, Sparkles } from "lucide-react";
import type { OverviewResponse, SequenceAnalysisReport } from "../types";

interface Props {
  data: OverviewResponse;
  busyAction: string | null;
  latestAnalysis: SequenceAnalysisReport | null;
  onAnalyzeSequence: () => Promise<void>;
  onStart: (dryRun: boolean) => Promise<void>;
  onStop: () => Promise<void>;
  onRefresh: () => Promise<void>;
  onSubmitSessionId: (sessionId: string) => Promise<void>;
  onSubmit2FA: (code: string) => Promise<void>;
  onNavigateSettings: () => void;
  onOpenRemoteLogin: (target?: "prsocial" | "instagram") => void;
}

const STATE_LABELS: Record<string, { label: string; tone: string }> = {
  working: { label: "يعمل بنشاط", tone: "text-emerald-700" },
  starting: { label: "جاري التشغيل", tone: "text-slate-700" },
  finishing: { label: "إكمال مهمة معلّقة", tone: "text-amber-700" },
  waiting_instagram: { label: "بانتظار جلسة إنستجرام", tone: "text-amber-700" },
  waiting_limit: { label: "بانتظار رفع حد الساعة", tone: "text-amber-700" },
  waiting_follow_review: { label: "بانتظار مراجعة المتابعات", tone: "text-amber-700" },
  waiting_platform: { label: "بانتظار توفر مهام", tone: "text-slate-700" },
  cooling_down: { label: "تهدئة بعد أخطاء متتالية", tone: "text-amber-700" },
  restricted: { label: "الحساب مقيّد", tone: "text-red-700" },
  idle: { label: "خامل — يراقب المهام", tone: "text-slate-600" },
  finished: { label: "انتهت الدورة", tone: "text-slate-600" },
};

const ROW_STATUS_LABELS: Record<string, { label: string; tone: string }> = {
  completed: { label: "مكتملة", tone: "text-emerald-700" },
  reviewing: { label: "قيد المراجعة", tone: "text-amber-700" },
  failed: { label: "فاشلة", tone: "text-red-700" },
  rejected: { label: "مرفوضة", tone: "text-red-700" },
  skipped: { label: "متخطاة", tone: "text-slate-500" },
  lost: { label: "مفقودة", tone: "text-slate-500" },
  duplicate: { label: "مكررة", tone: "text-slate-400" },
};

export function OperationsView({
  data,
  busyAction,
  latestAnalysis,
  onAnalyzeSequence,
  onStart,
  onStop,
  onRefresh,
  onSubmitSessionId,
  onSubmit2FA,
  onNavigateSettings,
  onOpenRemoteLogin,
}: Props) {
  const [statusFilter, setStatusFilter] = useState<string>("all");
  const [search, setSearch] = useState("");
  const [sessionId, setSessionId] = useState("");
  const [twoFaCode, setTwoFaCode] = useState("");
  const [copiedHealth, setCopiedHealth] = useState(false);

  const healthUrl = typeof window !== "undefined" ? `${window.location.origin}/api/health` : "/api/health";

  const { supervisor, status, ledger, configProblems, cookies, logs } = data;
  const stats = ledger.stats;

  const botStateKey = supervisor.running ? status?.state || "starting" : status?.state || "idle";
  const botStateMeta = STATE_LABELS[botStateKey] || { label: botStateKey, tone: "text-slate-700" };

  const filteredRows = useMemo(() => {
    const q = search.trim().toLowerCase();
    return ledger.recent.filter((r) => {
      if (statusFilter !== "all" && r.status !== statusFilter) return false;
      if (q && !String(r.target || "").toLowerCase().includes(q) && !String(r.detail || "").toLowerCase().includes(q)) {
        return false;
      }
      return true;
    });
  }, [ledger.recent, statusFilter, search]);

  const uptimeText = useMemo(() => {
    if (!supervisor.running || !supervisor.startedAt) return "غير نشط";
    const sec = Math.max(0, Math.floor((Date.now() - supervisor.startedAt) / 1000));
    const hrs = Math.floor(sec / 3600);
    const mins = Math.floor((sec % 3600) / 60);
    const rem = sec % 60;
    return `${String(hrs).padStart(2, "0")}:${String(mins).padStart(2, "0")}:${String(rem).padStart(2, "0")}`;
  }, [supervisor.running, supervisor.startedAt, data]);

  return (
    <div className="space-y-6">
      {configProblems.length > 0 && (
        <div className="bg-amber-50 border border-amber-200 rounded-lg p-4 flex flex-col sm:flex-row sm:items-center justify-between gap-4">
          <div className="space-y-1">
            <div className="flex items-center gap-2 text-sm font-semibold text-amber-900">
              <ShieldAlert className="w-4 h-4 shrink-0" />
              <span>يلزم استكمال بيانات الدخول أو استيراد الكوكيز لبدء التنفيذ الفعلي</span>
            </div>
            <p className="text-xs text-amber-800">{configProblems.join(" · ")}</p>
          </div>
          <div className="flex flex-wrap items-center gap-2 shrink-0">
            <button
              type="button"
              onClick={() => onOpenRemoteLogin(cookies.hasPrSocial ? "instagram" : "prsocial")}
              className="inline-flex items-center gap-2 px-4 py-2 text-xs font-semibold bg-amber-900 text-white rounded-md hover:bg-amber-800 transition-colors whitespace-nowrap shrink-0"
            >
              <span>تسجيل الدخول الحي الآن</span>
              <ArrowLeft className="w-3.5 h-3.5" />
            </button>
            <button
              type="button"
              onClick={onNavigateSettings}
              className="inline-flex items-center gap-2 px-3 py-2 text-xs font-medium bg-white border border-amber-300 text-amber-900 rounded-md hover:bg-amber-100 transition-colors whitespace-nowrap shrink-0"
            >
              <span>الإعدادات</span>
            </button>
          </div>
        </div>
      )}

      {/* 4-column KPI Strip */}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 bg-white border border-slate-200 rounded-lg divide-y sm:divide-y-0 sm:divide-x sm:divide-x-reverse divide-slate-200">
        <div className="p-5">
          <div className="text-xs text-slate-500 mb-1">الأرباح المحققة</div>
          <div className="text-2xl font-semibold text-slate-900 font-mono-tabular">
            ${stats.earned.toFixed(4)}
          </div>
          <div className="text-xs text-slate-500 mt-1.5 flex items-center gap-1.5">
            <span>قيد المراجعة:</span>
            <span className="font-mono-tabular text-amber-700">${stats.pending.toFixed(4)}</span>
          </div>
        </div>

        <div className="p-5">
          <div className="text-xs text-slate-500 mb-1">المهام المنفذة</div>
          <div className="text-2xl font-semibold text-slate-900 font-mono-tabular">
            {stats.completed}
          </div>
          <div className="text-xs text-slate-500 mt-1.5 flex flex-wrap items-center gap-2">
            <span>مراجعة: <strong className="font-mono-tabular text-slate-700">{stats.reviewing}</strong></span>
            <span aria-hidden="true">·</span>
            <span>فشل: <strong className="font-mono-tabular text-red-700">{stats.failed}</strong></span>
            <span aria-hidden="true">·</span>
            <span>
              النجاح:{" "}
              <strong className="font-mono-tabular text-emerald-700">
                {stats.completed + stats.reviewing + stats.failed > 0
                  ? Math.round(((stats.completed + stats.reviewing) / (stats.completed + stats.reviewing + stats.failed)) * 100)
                  : 100}%
              </strong>
            </span>
          </div>
        </div>

        <div className="p-5">
          <div className="text-xs text-slate-500 mb-1">المشرف التلقائي (24/7)</div>
          <div className={`text-lg font-semibold ${supervisor.running ? "text-emerald-700" : "text-slate-700"}`}>
            {supervisor.running ? "يعمل باستمرار" : "متوقف"}
          </div>
          <div className="text-xs text-slate-500 mt-2 flex items-center gap-2 font-mono-tabular">
            <span>PID: {supervisor.pid ?? "-"}</span>
            <span aria-hidden="true">·</span>
            <span>المدة: {uptimeText}</span>
            <span aria-hidden="true">·</span>
            <span>إعادة: {supervisor.restarts}</span>
          </div>
        </div>

        <div className="p-5">
          <div className="text-xs text-slate-500 mb-1">حالة المحرك والجلسات</div>
          <div className={`text-lg font-semibold ${botStateMeta.tone}`}>{botStateMeta.label}</div>
          <div className="text-xs text-slate-500 mt-2 flex flex-wrap items-center gap-2">
            <span>
              PR:{" "}
              <strong className={cookies.hasPrSocial ? "text-emerald-700" : "text-amber-700"}>
                {cookies.hasPrSocial ? "متصل" : "غير مسجل"}
              </strong>
            </span>
            <span aria-hidden="true">·</span>
            <span>
              إنستجرام:{" "}
              <strong className={status?.instagram === "ok" ? "text-emerald-700" : "text-amber-700"}>
                {status?.instagram === "ok" ? "متصل" : cookies.hasInstagramSession ? "محفوظ" : "غير مسجل"}
              </strong>
            </span>
            {(!cookies.hasPrSocial || !cookies.hasInstagramSession || status?.state === "waiting_instagram") && (
              <button
                type="button"
                onClick={() => onOpenRemoteLogin(cookies.hasPrSocial ? "instagram" : "prsocial")}
                className="text-indigo-700 hover:text-indigo-900 font-semibold underline underline-offset-2"
              >
                تسجيل دخول مباشر
              </button>
            )}
          </div>
        </div>
      </div>

      {/* Control Bar + Live Status + Quick Recovery */}
      <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
        <div className="lg:col-span-2 bg-white border border-slate-200 rounded-lg p-5 flex flex-col justify-between gap-4">
          <div className="flex flex-wrap items-center justify-between gap-4 border-b border-slate-100 pb-4">
            <div>
              <h2 className="text-base font-semibold text-slate-900">التحكم في التشغيل المستمر</h2>
              <p className="text-xs text-slate-500 mt-0.5">
                يقوم المشرف بإعادة تشغيل البوت تلقائياً خلال 5 ثوانٍ عند أي انقطاع أو انتهاء دورة دون توقف.
              </p>
            </div>
            <div className="flex items-center gap-2 shrink-0">
              {supervisor.running ? (
                <button
                  type="button"
                  disabled={busyAction !== null}
                  onClick={onStop}
                  className="inline-flex items-center gap-2 px-4 py-2 text-xs font-semibold bg-red-600 text-white rounded-md hover:bg-red-700 disabled:opacity-50 transition-colors whitespace-nowrap shrink-0"
                >
                  <Square className="w-3.5 h-3.5" />
                  <span>إيقاف البوت</span>
                </button>
              ) : (
                <>
                  <button
                    type="button"
                    disabled={busyAction !== null}
                    onClick={() => onStart(false)}
                    className="inline-flex items-center gap-2 px-4 py-2 text-xs font-semibold bg-slate-900 text-white rounded-md hover:bg-slate-800 disabled:opacity-50 transition-colors whitespace-nowrap shrink-0"
                  >
                    <Play className="w-3.5 h-3.5" />
                    <span>تشغيل مستمر (24/7)</span>
                  </button>
                  <button
                    type="button"
                    disabled={busyAction !== null}
                    onClick={() => onStart(true)}
                    className="inline-flex items-center gap-2 px-3 py-2 text-xs font-medium bg-white border border-slate-300 text-slate-700 rounded-md hover:bg-slate-50 disabled:opacity-50 transition-colors whitespace-nowrap shrink-0"
                  >
                    <span>تجربة Dry-Run</span>
                  </button>
                </>
              )}
              <button
                type="button"
                disabled={busyAction !== null}
                onClick={onAnalyzeSequence}
                className="inline-flex items-center gap-1.5 px-3 py-2 text-xs font-medium bg-indigo-50 border border-indigo-200 text-indigo-800 rounded-md hover:bg-indigo-100 disabled:opacity-50 transition-colors whitespace-nowrap shrink-0"
              >
                <Sparkles className="w-3.5 h-3.5" />
                <span>{busyAction === "analyze" ? "جاري التحليل..." : "تحليل التسلسل (Gemini)"}</span>
              </button>
              <button
                type="button"
                onClick={onRefresh}
                className="inline-flex items-center justify-center p-2 text-slate-600 border border-slate-200 rounded-md hover:bg-slate-50 transition-colors"
                title="تحديث فوري"
              >
                <RefreshCw className="w-4 h-4" />
              </button>
            </div>
          </div>

          <div className="space-y-2 text-xs">
            <div className="flex flex-wrap items-center justify-between gap-2 text-slate-600">
              <span>آخر مهمة: <strong className="font-mono-tabular text-slate-900">{status?.last_task || "-"}</strong></span>
              <span>آخر تحديث: <strong className="font-mono-tabular text-slate-900">{status?.when || "-"}</strong></span>
              <span>مهام مفتوحة: <strong className="font-mono-tabular text-slate-900">{status?.open_tasks ?? 0}</strong></span>
            </div>
            <div className="bg-slate-50 border border-slate-200 rounded-md px-3 py-2.5 text-slate-700 font-mono-tabular text-xs break-words">
              {status?.reason || (supervisor.running ? "البوت قيد التنفيذ والمراقبة..." : "البوت متوقف حالياً. اضغط «تشغيل مستمر (24/7)» لبدء العمل.")}
            </div>
            <div className="flex flex-wrap items-center justify-between gap-2 pt-1 text-[11px] text-slate-500">
              <span>لضمان عدم توقف Render عند إغلاق الهاتف، اضبط فحص كل 5 دقائق على هذا الرابط:</span>
              <div className="flex items-center gap-1.5 min-w-0">
                <code dir="ltr" className="px-2 py-0.5 bg-slate-100 border border-slate-200 rounded text-slate-700 font-mono-tabular truncate max-w-[260px]">
                  {healthUrl}
                </code>
                <button
                  type="button"
                  onClick={() => {
                    navigator.clipboard?.writeText(healthUrl);
                    setCopiedHealth(true);
                    setTimeout(() => setCopiedHealth(false), 1800);
                  }}
                  className="inline-flex items-center gap-1 px-2 py-0.5 border border-slate-200 rounded hover:bg-slate-100 text-slate-700 shrink-0"
                  title="نسخ رابط الاستيقاظ التلقائي"
                >
                  {copiedHealth ? <Check className="w-3 h-3 text-emerald-600" /> : <Copy className="w-3 h-3" />}
                  <span>{copiedHealth ? "تم النسخ" : "نسخ"}</span>
                </button>
              </div>
            </div>
          </div>
        </div>

        {/* Quick Session & 2FA Recovery */}
        <div className="bg-white border border-slate-200 rounded-lg p-5 space-y-4">
          <div className="flex items-center gap-2 text-sm font-semibold text-slate-900">
            <KeyRound className="w-4 h-4 text-slate-500" />
            <span>تجديد سريع للجلسة ورمز 2FA</span>
          </div>

          <form
            onSubmit={async (e) => {
              e.preventDefault();
              if (!sessionId.trim()) return;
              await onSubmitSessionId(sessionId.trim());
              setSessionId("");
            }}
            className="space-y-1.5"
          >
            <label className="block text-xs text-slate-600">تحديث Instagram sessionid (يلتقطه البوت فوراً بدون إيقاف)</label>
            <div className="flex gap-2">
              <input
                type="text"
                dir="ltr"
                value={sessionId}
                onChange={(e) => setSessionId(e.target.value)}
                placeholder="11352732161%3A..."
                className="flex-1 min-w-0 px-3 py-1.5 text-xs font-mono-tabular border border-slate-300 rounded-md focus:outline-none focus:ring-2 focus:ring-slate-900"
              />
              <button
                type="submit"
                disabled={!sessionId.trim() || busyAction !== null}
                className="px-3 py-1.5 text-xs font-semibold bg-slate-900 text-white rounded-md hover:bg-slate-800 disabled:opacity-50 whitespace-nowrap shrink-0"
              >
                حفظ
              </button>
            </div>
          </form>

          <form
            onSubmit={async (e) => {
              e.preventDefault();
              if (!twoFaCode.trim()) return;
              await onSubmit2FA(twoFaCode.trim());
              setTwoFaCode("");
            }}
            className="space-y-1.5"
          >
            <label className="block text-xs text-slate-600">إرسال رمز تحقق 2FA يدوي (state/code.txt)</label>
            <div className="flex gap-2">
              <input
                type="text"
                dir="ltr"
                value={twoFaCode}
                onChange={(e) => setTwoFaCode(e.target.value)}
                placeholder="123456"
                className="flex-1 min-w-0 px-3 py-1.5 text-xs font-mono-tabular border border-slate-300 rounded-md focus:outline-none focus:ring-2 focus:ring-slate-900"
              />
              <button
                type="submit"
                disabled={!twoFaCode.trim() || busyAction !== null}
                className="px-3 py-1.5 text-xs font-medium bg-white border border-slate-300 text-slate-800 rounded-md hover:bg-slate-50 disabled:opacity-50 whitespace-nowrap shrink-0"
              >
                إرسال الرمز
              </button>
            </div>
          </form>
        </div>
      </div>

      {latestAnalysis && (
        <div className="bg-white border border-indigo-200 rounded-lg p-5 space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-100 pb-3">
            <div className="flex items-center gap-2 text-sm font-semibold text-slate-900">
              <Sparkles className="w-4 h-4 text-indigo-600 shrink-0" />
              <span>{latestAnalysis.headline}</span>
            </div>
            <span className="text-xs text-slate-500 font-mono-tabular">
              {latestAnalysis.recommendedCommand !== "none" ? `الإجراء المقترح: ${latestAnalysis.recommendedCommand}` : "تسلسل سليم"}
            </span>
          </div>
          <div className="grid grid-cols-1 md:grid-cols-3 gap-4 text-xs">
            <div className="bg-slate-50 rounded-md p-3 space-y-1">
              <div className="font-semibold text-slate-700">تتبّع خطوات التنفيذ</div>
              <p className="text-slate-600 leading-relaxed">{latestAnalysis.stepsOrder || "-"}</p>
            </div>
            <div className="bg-slate-50 rounded-md p-3 space-y-1">
              <div className="font-semibold text-slate-700">تشخيص الحالة</div>
              <p className="text-slate-600 leading-relaxed">{latestAnalysis.rootCause || "-"}</p>
            </div>
            <div className="bg-indigo-50/70 rounded-md p-3 space-y-1">
              <div className="font-semibold text-indigo-900">الخطوة التالية الموصى بها</div>
              <p className="text-indigo-800 leading-relaxed">{latestAnalysis.nextAction || "-"}</p>
            </div>
          </div>
        </div>
      )}

      {/* Live Logs */}
      <div className="bg-white border border-slate-200 rounded-lg overflow-hidden">
        <div className="px-5 py-3 border-b border-slate-200 flex items-center justify-between gap-4">
          <h3 className="text-sm font-semibold text-slate-900">سجل التشغيل المباشر (state/all_day.log)</h3>
          <span className="text-xs text-slate-500 font-mono-tabular">{logs.length} سطر</span>
        </div>
        <div
          dir="ltr"
          className="bg-slate-950 text-slate-200 font-mono-tabular text-xs p-4 h-64 overflow-y-auto space-y-1 leading-relaxed"
        >
          {logs.length === 0 ? (
            <div className="text-slate-500">لا توجد سجلات بعد — شغّل البوت أو نفّذ فحص البيئة لظهور المخرجات هنا.</div>
          ) : (
            logs.map((line, i) => (
              <div key={i} className="whitespace-pre-wrap break-all">
                {line}
              </div>
            ))
          )}
        </div>
      </div>

      {/* Ledger History Table */}
      <div className="bg-white border border-slate-200 rounded-lg overflow-hidden">
        <div className="px-5 py-3.5 border-b border-slate-200 flex flex-wrap items-center justify-between gap-3">
          <h3 className="text-sm font-semibold text-slate-900">سجل المهام والأرباح (ledger.sqlite3)</h3>
          <div className="flex flex-wrap items-center gap-2">
            <input
              type="text"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="بحث بالحساب أو التفاصيل..."
              className="px-3 py-1.5 text-xs border border-slate-300 rounded-md focus:outline-none focus:ring-2 focus:ring-slate-900"
            />
            <div className="flex items-center gap-1 p-1 bg-slate-100 rounded-md">
              {[
                ["all", "الكل"],
                ["completed", "مكتملة"],
                ["reviewing", "مراجعة"],
                ["skipped", "متخطاة"],
                ["failed", "فاشلة"],
              ].map(([key, label]) => (
                <button
                  key={key}
                  type="button"
                  onClick={() => setStatusFilter(key)}
                  className={`px-2.5 py-1 text-xs font-medium rounded transition-colors whitespace-nowrap shrink-0 ${
                    statusFilter === key
                      ? "bg-white text-slate-900 shadow-sm"
                      : "text-slate-600 hover:text-slate-900"
                  }`}
                >
                  {label}
                </button>
              ))}
            </div>
          </div>
        </div>

        <div className="overflow-x-auto">
          <table className="w-full text-right text-xs">
            <thead className="bg-slate-50 text-slate-500 border-b border-slate-200">
              <tr>
                <th className="py-2.5 px-4 font-medium">#</th>
                <th className="py-2.5 px-4 font-medium">الحالة</th>
                <th className="py-2.5 px-4 font-medium">الحساب المستهدف</th>
                <th className="py-2.5 px-4 font-medium">النوع</th>
                <th className="py-2.5 px-4 font-medium">المكافأة</th>
                <th className="py-2.5 px-4 font-medium">التفاصيل</th>
                <th className="py-2.5 px-4 font-medium">الوقت (UTC)</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {filteredRows.length === 0 ? (
                <tr>
                  <td colSpan={7} className="py-8 text-center text-slate-500">
                    لا توجد مهام مسجلة تطابق الفلتر الحالي.
                  </td>
                </tr>
              ) : (
                filteredRows.map((row) => {
                  const meta = ROW_STATUS_LABELS[row.status] || { label: row.status, tone: "text-slate-700" };
                  return (
                    <tr key={row.id} className="hover:bg-slate-50">
                      <td className="py-2.5 px-4 font-mono-tabular text-slate-500">{row.id}</td>
                      <td className={`py-2.5 px-4 font-semibold ${meta.tone}`}>{meta.label}</td>
                      <td className="py-2.5 px-4 font-mono-tabular text-slate-900" dir="ltr">
                        {row.target || "-"}
                      </td>
                      <td className="py-2.5 px-4 text-slate-600">{row.action || "-"}</td>
                      <td className="py-2.5 px-4 font-mono-tabular text-slate-900">
                        ${Number(row.reward || 0).toFixed(4)}
                      </td>
                      <td className="py-2.5 px-4 text-slate-600 max-w-md whitespace-normal break-words" title={row.detail || ""}>{row.detail || "-"}</td>
                      <td className="py-2.5 px-4 font-mono-tabular text-slate-500" dir="ltr">
                        {row.created_at}
                      </td>
                    </tr>
                  );
                })
              )}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}
