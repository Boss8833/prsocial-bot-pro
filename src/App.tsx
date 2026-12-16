import { useCallback, useEffect, useMemo, useState } from "react";
import { Activity, Settings, Terminal, Play, Square, Cloud, LogOut } from "lucide-react";
import { onAuthStateChanged, type User } from "firebase/auth";
import { OperationsView } from "./components/OperationsView";
import { SettingsView } from "./components/SettingsView";
import { DiagnosticsView } from "./components/DiagnosticsView";
import { auth, signInWithGoogle, signOutUser } from "./firebase";
import {
  loadCloudSnapshot,
  saveSequenceAnalysisToCloud,
  syncOverviewToCloud,
} from "./services/cloudSync";
import type {
  BotConfig,
  LedgerRow,
  LedgerStats,
  OverviewResponse,
  SequenceAnalysisReport,
} from "./types";

type Tab = "operations" | "settings" | "diagnostics";

export default function App() {
  const [tab, setTab] = useState<Tab>("operations");
  const [overview, setOverview] = useState<OverviewResponse | null>(null);
  const [config, setConfig] = useState<BotConfig | null>(null);
  const [busyAction, setBusyAction] = useState<string | null>(null);
  const [notice, setNotice] = useState<{ kind: "ok" | "error"; text: string } | null>(null);
  const [authReady, setAuthReady] = useState(false);
  const [user, setUser] = useState<User | null>(null);
  const [cloudStats, setCloudStats] = useState<LedgerStats | null>(null);
  const [cloudRecent, setCloudRecent] = useState<LedgerRow[]>([]);
  const [latestAnalysis, setLatestAnalysis] = useState<SequenceAnalysisReport | null>(null);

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
    const timer = setInterval(loadOverview, 6000);
    return () => clearInterval(timer);
  }, [loadOverview, loadConfig]);

  useEffect(() => {
    const unsub = onAuthStateChanged(auth, (u) => {
      setUser(u);
      setAuthReady(true);
    });
    return unsub;
  }, []);

  useEffect(() => {
    if (!authReady || !user?.uid) {
      setCloudStats(null);
      setCloudRecent([]);
      return;
    }
    let cancelled = false;
    void loadCloudSnapshot(user.uid).then((snap) => {
      if (cancelled) return;
      setCloudStats(snap.stats);
      setCloudRecent(snap.recent);
      if (snap.analyses.length > 0) {
        setLatestAnalysis((prev) => prev || snap.analyses[0]);
      }
    });
    return () => {
      cancelled = true;
    };
  }, [authReady, user?.uid]);

  useEffect(() => {
    if (!authReady || !user?.uid || !overview) return;
    void syncOverviewToCloud(user.uid, overview);
  }, [authReady, user?.uid, overview]);

  const effectiveOverview = useMemo<OverviewResponse | null>(() => {
    if (!overview) return null;
    const localEmpty = overview.ledger.stats.total === 0 && overview.ledger.recent.length === 0;
    if (localEmpty && cloudStats) {
      return {
        ...overview,
        ledger: {
          stats: cloudStats,
          recent: cloudRecent,
        },
      };
    }
    return overview;
  }, [overview, cloudStats, cloudRecent]);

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

  const handleAnalyzeSequence = async () => {
    setBusyAction("analyze");
    try {
      const res = await fetch("/api/ai/analyze-sequence", { method: "POST" });
      const data = await res.json();
      if (!res.ok || !data.analysis) {
        showNotice("error", data.error || "تعذر تحليل تسلسل المهام");
        return;
      }
      const report = data.analysis as SequenceAnalysisReport;
      setLatestAnalysis(report);
      if (user?.uid) {
        await saveSequenceAnalysisToCloud(user.uid, report);
      }
      showNotice("ok", "تم تحليل تسلسل المهام عبر Gemini بنجاح");
    } catch {
      showNotice("error", "تعذر الاتصال بخدمة التحليل");
    } finally {
      setBusyAction(null);
    }
  };

  const handleCloudSignIn = async () => {
    setBusyAction("auth");
    try {
      await signInWithGoogle();
      showNotice("ok", "تم ربط حسابك السحابي لحفظ السجل تلقائياً");
    } catch {
      showNotice("error", "تعذر تسجيل الدخول السحابي عبر Google");
    } finally {
      setBusyAction(null);
    }
  };

  const handleCloudSignOut = async () => {
    setBusyAction("auth");
    try {
      await signOutUser();
      showNotice("ok", "تم تسجيل الخروج من المزامنة السحابية");
    } finally {
      setBusyAction(null);
    }
  };

  const running = Boolean(effectiveOverview?.supervisor.running);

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

        <div className="p-4 border-t border-slate-800 text-xs text-slate-400 space-y-2.5">
          <div className="hidden lg:flex items-center justify-between">
            <span>حالة المشرف</span>
            <span className={running ? "text-emerald-400 font-semibold" : "text-slate-400"}>
              {running ? "يعمل" : "متوقف"}
            </span>
          </div>
          <div className="hidden lg:flex items-center justify-between">
            <span>الأرباح المسجلة</span>
            <span className="font-mono-tabular text-slate-200">
              ${(effectiveOverview?.ledger.stats.earned ?? 0).toFixed(4)}
            </span>
          </div>
          {user ? (
            <div className="pt-2 border-t border-slate-800 flex items-center justify-between gap-2">
              <div className="min-w-0">
                <div className="text-[11px] text-emerald-400 font-medium flex items-center gap-1">
                  <Cloud className="w-3 h-3 shrink-0" />
                  <span>سجل محفوظ سحابياً</span>
                </div>
                <div className="text-[11px] text-slate-400 truncate" dir="ltr" title={user.email || ""}>
                  {user.email || "Google Sync"}
                </div>
              </div>
              <button
                type="button"
                disabled={busyAction !== null}
                onClick={handleCloudSignOut}
                className="p-1.5 rounded hover:bg-slate-800 text-slate-400 hover:text-white shrink-0"
                title="تسجيل الخروج"
              >
                <LogOut className="w-3.5 h-3.5" />
              </button>
            </div>
          ) : (
            <button
              type="button"
              disabled={!authReady || busyAction !== null}
              onClick={handleCloudSignIn}
              className="w-full inline-flex items-center justify-center gap-2 px-3 py-2 text-xs font-medium bg-slate-800 text-slate-100 rounded-md hover:bg-slate-700 disabled:opacity-50 transition-colors"
            >
              <Cloud className="w-3.5 h-3.5 shrink-0" />
              <span>حفظ السجل في قاعدة البيانات</span>
            </button>
          )}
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

          {!effectiveOverview ? (
            <div className="bg-white border border-slate-200 rounded-lg p-8 text-sm text-slate-500">
              جاري تحميل حالة البوت...
            </div>
          ) : tab === "operations" ? (
            <OperationsView
              data={effectiveOverview}
              busyAction={busyAction}
              latestAnalysis={latestAnalysis}
              onAnalyzeSequence={handleAnalyzeSequence}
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
              cookies={effectiveOverview.cookies}
              busyAction={busyAction}
              onSaveConfig={handleSaveConfig}
              onImportCookiesJson={handleImportCookiesJson}
              onImportSessionId={handleImportSessionId}
              onImportTokens={handleImportTokens}
            />
          ) : (
            <DiagnosticsView
              data={effectiveOverview}
              onRunAction={handleRunAction}
              onRunTest={handleRunTest}
            />
          )}
        </main>
      </div>
    </div>
  );
}
