import { useState } from "react";
import { Terminal, CheckCircle2, XCircle } from "lucide-react";
import type { OverviewResponse } from "../types";

interface Props {
  data: OverviewResponse;
  onRunAction: (cmd: string) => Promise<{ ok: boolean; output: string }>;
  onRunTest: (test: string) => Promise<{ ok: boolean; output: string; durationMs: number }>;
}

const CLI_ACTIONS = [
  { cmd: "doctor", label: "فحص البيئة (doctor)" },
  { cmd: "status", label: "ملخص السجل (status)" },
  { cmd: "account", label: "فحص الحساب والرصيد (account)" },
  { cmd: "tasks", label: "عرض المهام المتاحة (tasks)" },
  { cmd: "resume", label: "استكمال المهام المعلّقة (resume)" },
  { cmd: "reconcile", label: "تسوية المراجعات (reconcile)" },
  { cmd: "login", label: "اختبار تسجيل الدخول (login)" },
];

const TESTS = [
  { id: "test_e2e", label: "اختبار المسار الكامل (test_e2e)" },
  { id: "test_resume", label: "اختبار استكمال مهمة معلّقة (test_resume)" },
  { id: "test_review", label: "اختبار قيد المراجعة والتسوية (test_review)" },
  { id: "test_blocked", label: "اختبار صمود الجلسة المقطوعة (test_blocked)" },
  { id: "test_limit", label: "اختبار انتظار حد الساعة (test_limit)" },
];

export function DiagnosticsView({ data, onRunAction, onRunTest }: Props) {
  const [runningLabel, setRunningLabel] = useState<string | null>(null);
  const [result, setResult] = useState<{ title: string; ok: boolean; output: string } | null>(null);

  const { env } = data;

  return (
    <div className="space-y-6">
      {/* Environment Table */}
      <div className="bg-white border border-slate-200 rounded-lg p-5">
        <h2 className="text-base font-semibold text-slate-900 mb-3">جاهزية بيئة التشغيل</h2>
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4 text-xs">
          <div className="border border-slate-200 rounded-md p-3">
            <div className="text-slate-500">Python Runtime</div>
            <div className={`mt-1 font-semibold ${env.pythonOk ? "text-emerald-700" : "text-red-700"}`}>
              {env.pythonOk ? "متاح (Python 3)" : "غير متاح"}
            </div>
          </div>
          <div className="border border-slate-200 rounded-md p-3">
            <div className="text-slate-500">Playwright & Requests</div>
            <div className={`mt-1 font-semibold ${env.playwrightOk && env.requestsOk ? "text-emerald-700" : "text-red-700"}`}>
              {env.playwrightOk && env.requestsOk ? "مثبت وجاهز" : "مكتبات ناقصة"}
            </div>
          </div>
          <div className="border border-slate-200 rounded-md p-3 sm:col-span-2">
            <div className="text-slate-500">مسار Chromium المكتشف تلقائياً</div>
            <div className="mt-1 font-mono-tabular text-slate-900 truncate" dir="ltr" title={env.chromiumPath}>
              {env.chromiumPath || "غير مكتشف"}
            </div>
          </div>
        </div>
      </div>

      {/* CLI Commands & Automated Tests */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        <div className="bg-white border border-slate-200 rounded-lg p-5 space-y-3">
          <h3 className="text-sm font-semibold text-slate-900">أوامر البوت المباشرة (CLI)</h3>
          <p className="text-xs text-slate-500">تنفيذ أوامر الفحص أو التسوية على حسابك مباشرة من الواجهة.</p>
          <div className="flex flex-wrap gap-2">
            {CLI_ACTIONS.map((item) => (
              <button
                key={item.cmd}
                type="button"
                disabled={runningLabel !== null}
                onClick={async () => {
                  setRunningLabel(item.label);
                  const res = await onRunAction(item.cmd);
                  setResult({ title: item.label, ok: res.ok, output: res.output });
                  setRunningLabel(null);
                }}
                className="px-3 py-2 text-xs font-medium bg-white border border-slate-300 text-slate-800 rounded-md hover:bg-slate-50 disabled:opacity-50 transition-colors whitespace-nowrap shrink-0"
              >
                {runningLabel === item.label ? "جاري التنفيذ..." : item.label}
              </button>
            ))}
          </div>
        </div>

        <div className="bg-white border border-slate-200 rounded-lg p-5 space-y-3">
          <h3 className="text-sm font-semibold text-slate-900">اختبارات المحاكاة الشاملة (Mock E2E)</h3>
          <p className="text-xs text-slate-500">تشغّل سيرفر محلي يحاكي PR.SOCIAL وإنستجرام للتأكد من سلامة المتصفح والمنطق.</p>
          <div className="flex flex-wrap gap-2">
            {TESTS.map((t) => (
              <button
                key={t.id}
                type="button"
                disabled={runningLabel !== null}
                onClick={async () => {
                  setRunningLabel(t.label);
                  const res = await onRunTest(t.id);
                  setResult({
                    title: `${t.label} (${(res.durationMs / 1000).toFixed(1)}s)`,
                    ok: res.ok,
                    output: res.output,
                  });
                  setRunningLabel(null);
                }}
                className="px-3 py-2 text-xs font-medium bg-slate-900 text-white rounded-md hover:bg-slate-800 disabled:opacity-50 transition-colors whitespace-nowrap shrink-0"
              >
                {runningLabel === t.label ? "جاري الاختبار..." : t.label}
              </button>
            ))}
          </div>
        </div>
      </div>

      {/* Output Console */}
      <div className="bg-white border border-slate-200 rounded-lg overflow-hidden">
        <div className="px-5 py-3 border-b border-slate-200 flex items-center justify-between gap-4">
          <div className="flex items-center gap-2 text-sm font-semibold text-slate-900">
            <Terminal className="w-4 h-4 text-slate-500" />
            <span>{result ? result.title : "مخرجات الأوامر والاختبارات"}</span>
          </div>
          {result && (
            <span className={`inline-flex items-center gap-1.5 text-xs font-semibold ${result.ok ? "text-emerald-700" : "text-red-700"}`}>
              {result.ok ? <CheckCircle2 className="w-4 h-4" /> : <XCircle className="w-4 h-4" />}
              <span>{result.ok ? "نجاح" : "فشل"}</span>
            </span>
          )}
        </div>
        <pre
          dir="ltr"
          className="bg-slate-950 text-slate-200 font-mono-tabular text-xs p-4 min-h-56 max-h-96 overflow-auto whitespace-pre-wrap break-words"
        >
          {runningLabel
            ? `Running ${runningLabel}...`
            : result?.output || "اختر أمراً أو اختباراً من الأعلى لعرض نتائجه الكاملة هنا."}
        </pre>
      </div>
    </div>
  );
}
