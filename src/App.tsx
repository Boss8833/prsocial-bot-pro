import { useCallback, useEffect, useState } from "react";
import { Activity, Settings, Terminal, Play, Square } from "lucide-react";
import { OperationsView } from "./components/OperationsView";
import { SettingsView } from "./components/SettingsView";
import { DiagnosticsView } from "./components/DiagnosticsView";
import type { BotConfig, OverviewResponse } from "./types";

type Tab = "operations" | "settings" | "diagnostics";

export default function App() {
  const [tab, setTab] = useState<Tab>("operations");
  const [overview, setOverview] = useState<OverviewResponse | null>(null);
  const [config, setConfig] = useState<BotConfig | null>(null);
  const [busyAction, setBusyAction] = useState<string | null>(null);
  const [notice, setNotice] = useState<{ kind: "ok" | "error"; text: string } | null>(null);

  const loadOverview = useCallback(async () => {
    try {
      const res = await fetch("/api/overview");
      if (!res.ok) return;
      const json = (await res.json()) as OverviewResponse;
      setOverview(json);
    } catch {
      // ignore transient poll errors
    }
  }, []);

  const loadConfig = useCallback(async () => {
    try {
      const res = await fetch("/api/config");
      if (!res.ok) return;
      const json = (await res.json()) as BotConfig;
      setConfig(json);
    } catch {
      // ignore
    }
  }, []);

  useEffect(() => {
    loadOverview();
    loadConfig();
    const timer = setInterval(loadOverview, 4000);
    return () => clearInterval(timer);
  }, [loadOverview, loadConfig]);

  const showNotice = (kind: "ok" | "error", text: string) => {
    setNotice({ kind, text });
    setTimeout(() => setNotice(null), 5000);
  };

  const handleStart = async (dryRun: boolean) => {
    setBusyAction("start");
    try {
      const res = await fetch("/api/supervisor/start", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ dryRun }),
      });
      const data = await res.json();
      if (!res.ok) {
        showNotice("error", data.error || "تعذر تشغيل البوت");
      } else {
        showNotice("ok", dryRun ? "بدأ التشغيل التجريبي المستمر" : "بدأ التشغيل المستمر 24/7 بنجاح");
        await loadOverview();
      }
    } finally {
      setBusyAction(null);
    }
  };

  const handleStop = async () => {
    setBusyAction("stop");
    try {
      await fetch("/api/supervisor/stop", { method: "POST" });
      showNotice("ok", "تم إرسال أمر إيقاف البوت");
      await loadOverview();
    } finally {
      setBusyAction(null);
    }
  };

  const handleSaveConfig = async (next: BotConfig) => {
    setBusyAction("save-config");
    try {
      const res = await fetch("/api/config", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(next),
      });
      const data = await res.json();
      if (!res.ok) {
        showNotice("error", data.error || "فشل حفظ الإعدادات");
      } else {
        setConfig(data.config);
        showNotice("ok", "تم حفظ ملف الإعدادات بنجاح");
        await loadOverview();
      }
    } finally {
      setBusyAction(null);
    }
  };

  const handleImportSessionId = async (sessionid: string) => {
    setBusyAction("sessionid");
    try {
      const res = await fetch("/api/cookies", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ mode: "sessionid", sessionid }),
      });
      const data = await res.json();
      if (!res.ok) {
        showNotice("error", data.error || "تعذر حفظ sessionid");
      } else {
        showNotice("ok", "تم تحديث sessionid لإنستجرام وسيلتقطه البوت تلقائياً");
        await loadOverview();
      }
    } finally {
      setBusyAction(null);
    }
  };

  const handleImportCookiesJson = async (raw: string) => {
    setBusyAction("cookies");
    try {
      const res = await fetch("/api/cookies", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ mode: "json", cookies: raw }),
      });
      const data = await res.json();
      if (!res.ok) {
        showNotice("error", data.error || "تعذر استيراد الكوكيز");
      } else {
        showNotice("ok", `تم استيراد ${data.cookies?.count || 0} كوكي بنجاح`);
        await loadOverview();
      }
    } finally {
      setBusyAction(null);
    }
  };

  const handleImportTokens = async (prToken: string, igSessionId: string, verify: boolean) => {
    setBusyAction("tokens");
    try {
      const res = await fetch("/api/cookies", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ mode: "tokens", prToken, igSessionId, verify }),
      });
      const data = await res.json();
      if (!res.ok) {
        showNotice("error", data.error || "تعذر التحقق من التوكنات");
      } else {
        showNotice(
          "ok",
          verify
            ? "تم تسجيل الدخول بالتوكنات وحفظ الجلسة في المتصفح بنجاح"
            : "تم حفظ التوكنات في state/cookies.json بنجاح"
        );
        await loadOverview();
      }
    } finally {
      setBusyAction(null);
    }
  };

  const handleSubmit2FA = async (code: string) => {
    setBusyAction("2fa");
    try {
      const res = await fetch("/api/2fa", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ code }),
      });
      if (res.ok) {
        showNotice("ok", "تم حفظ رمز التحقق في state/code.txt");
        await loadOverview();
      } else {
        showNotice("error", "تعذر إرسال رمز التحقق");
      }
    } finally {
      setBusyAction(null);
    }
  };

  const handleRunAction = async (cmd: string) => {
    const res = await fetch("/api/action", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ cmd }),
    });
    const data = await res.json();
    await loadOverview();
    return { ok: Boolean(data.ok), output: String(data.output || data.error || "") };
  };

  const handleRunTest = async (test: string) => {
    const res = await fetch("/api/tests/run", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ test }),
    });
    const data = await res.json();
    return {
      ok: Boolean(data.ok),
      output: String(data.output || data.error || ""),
      durationMs: Number(data.durationMs || 0),
    };
  };

  const running = Boolean(overview?.supervisor.running);

  return (
    <div className="min-h-screen bg-slate-50 text-slate-900 flex flex-col lg:flex-row">
      {/* Sidebar */}
      <aside className="w-full lg:w-64 bg-slate-900 text-slate-100 shrink-0 flex flex-col justify-between">
        <div>
          <div className="px-6 py-5 border-b border-slate-800">
            <span className="text-base font-bold tracking-tight text-white whitespace-nowrap">
              PR.SOCIAL Bot
            </span>
          </div>
          <nav className="p-3 flex lg:flex-col gap-1 overflow-x-auto">
            <button
              type="button"
              onClick={() => setTab("operations")}
              className={`flex items-center gap-3 px-3 py-2.5 text-xs font-medium rounded-md transition-colors whitespace-nowrap shrink-0 ${
                tab === "operations"
                  ? "bg-slate-800 text-white"
                  : "text-slate-300 hover:bg-slate-800/60 hover:text-white"
              }`}
            >
              <Activity className="w-4 h-4 shrink-0" />
              <span>لوحة التشغيل</span>
            </button>
            <button
              type="button"
              onClick={() => setTab("settings")}
              className={`flex items-center gap-3 px-3 py-2.5 text-xs font-medium rounded-md transition-colors whitespace-nowrap shrink-0 ${
                tab === "settings"
                  ? "bg-slate-800 text-white"
                  : "text-slate-300 hover:bg-slate-800/60 hover:text-white"
              }`}
            >
              <Settings className="w-4 h-4 shrink-0" />
              <span>الإعدادات والجلسات</span>
            </button>
            <button
              type="button"
              onClick={() => setTab("diagnostics")}
              className={`flex items-center gap-3 px-3 py-2.5 text-xs font-medium rounded-md transition-colors whitespace-nowrap shrink-0 ${
                tab === "diagnostics"
                  ? "bg-slate-800 text-white"
                  : "text-slate-300 hover:bg-slate-800/60 hover:text-white"
              }`}
            >
              <Terminal className="w-4 h-4 shrink-0" />
              <span>الاختبارات والأوامر</span>
            </button>
          </nav>
        </div>

        <div className="hidden lg:block p-4 border-t border-slate-800 text-xs text-slate-400 space-y-1">
          <div className="flex items-center justify-between">
            <span>حالة المشرف</span>
            <span className={running ? "text-emerald-400 font-semibold" : "text-slate-400"}>
              {running ? "يعمل" : "متوقف"}
            </span>
          </div>
          <div className="flex items-center justify-between">
            <span>الأرباح المسجلة</span>
            <span className="font-mono-tabular text-slate-200">
              ${(overview?.ledger.stats.earned ?? 0).toFixed(4)}
            </span>
          </div>
        </div>
      </aside>

      {/* Main Content */}
      <div className="flex-1 min-w-0 flex flex-col">
        <header className="bg-white border-b border-slate-200 px-6 py-3.5 flex items-center justify-between gap-8">
          <div className="text-sm font-semibold text-slate-900 whitespace-nowrap shrink-0">
            {tab === "operations" && "التشغيل والمراقبة المستمرة"}
            {tab === "settings" && "إعدادات الحسابات والكوكيز"}
            {tab === "diagnostics" && "الاختبارات وفحص البيئة"}
          </div>

          <div className="flex items-center gap-3 shrink-0">
            {running ? (
              <button
                type="button"
                disabled={busyAction !== null}
                onClick={handleStop}
                className="inline-flex items-center gap-2 px-4 py-2 text-xs font-semibold bg-red-600 text-white rounded-md hover:bg-red-700 disabled:opacity-50 transition-colors whitespace-nowrap shrink-0"
              >
                <Square className="w-3.5 h-3.5" />
                <span>إيقاف</span>
              </button>
            ) : (
              <button
                type="button"
                disabled={busyAction !== null}
                onClick={() => handleStart(false)}
                className="inline-flex items-center gap-2 px-4 py-2 text-xs font-semibold bg-slate-900 text-white rounded-md hover:bg-slate-800 disabled:opacity-50 transition-colors whitespace-nowrap shrink-0"
              >
                <Play className="w-3.5 h-3.5" />
                <span>تشغيل مستمر</span>
              </button>
            )}
          </div>
        </header>

        <main className="flex-1 p-6 max-w-7xl w-full mx-auto space-y-5">
          {notice && (
            <div
              className={`px-4 py-3 rounded-md text-xs font-medium border ${
                notice.kind === "ok"
                  ? "bg-emerald-50 border-emerald-200 text-emerald-900"
                  : "bg-red-50 border-red-200 text-red-900"
              }`}
            >
              {notice.text}
            </div>
          )}

          {!overview ? (
            <div className="bg-white border border-slate-200 rounded-lg p-8 text-sm text-slate-500">
              جاري تحميل حالة البوت...
            </div>
          ) : tab === "operations" ? (
            <OperationsView
              data={overview}
              busyAction={busyAction}
              onStart={handleStart}
              onStop={handleStop}
              onRefresh={loadOverview}
              onSubmitSessionId={handleImportSessionId}
              onSubmit2FA={handleSubmit2FA}
              onNavigateSettings={() => setTab("settings")}
            />
          ) : tab === "settings" ? (
            <SettingsView
              config={config}
              cookies={overview.cookies}
              busyAction={busyAction}
              onSaveConfig={handleSaveConfig}
              onImportCookiesJson={handleImportCookiesJson}
              onImportSessionId={handleImportSessionId}
              onImportTokens={handleImportTokens}
            />
          ) : (
            <DiagnosticsView
              data={overview}
              onRunAction={handleRunAction}
              onRunTest={handleRunTest}
            />
          )}
        </main>
      </div>
    </div>
  );
}
