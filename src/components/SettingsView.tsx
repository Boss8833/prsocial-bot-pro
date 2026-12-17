import { useEffect, useState } from "react";
import { Save, Upload } from "lucide-react";
import { RemoteLoginPanel, type RemoteActionPayload } from "./RemoteLoginPanel";
import type { BotConfig, CookiesSummary, RemoteLoginSnapshot, SessionVaultMeta } from "../types";

interface Props {
  config: BotConfig | null;
  cookies: CookiesSummary;
  cloudSignedIn: boolean;
  authReady: boolean;
  vaultMeta: SessionVaultMeta | null;
  vaultPin: string;
  vaultLockedError: boolean;
  remoteActive: boolean;
  remoteSnapshot: RemoteLoginSnapshot | null;
  busyAction: string | null;
  onVaultPinChange: (pin: string) => void;
  onCloudSignIn: () => Promise<void>;
  onSaveVaultNow: () => Promise<void>;
  onRestoreVaultNow: () => Promise<void>;
  onStartRemoteLogin: (target: "prsocial" | "instagram") => Promise<void>;
  onRemoteAction: (payload: RemoteActionPayload) => Promise<void>;
  onSaveConfig: (next: BotConfig) => Promise<void>;
  onImportCookiesJson: (raw: string) => Promise<void>;
  onImportSessionId: (sid: string) => Promise<void>;
  onImportTokens: (prToken: string, igSessionId: string, verify: boolean) => Promise<void>;
}

export function SettingsView({
  config,
  cookies,
  cloudSignedIn,
  authReady,
  vaultMeta,
  vaultPin,
  vaultLockedError,
  remoteActive,
  remoteSnapshot,
  busyAction,
  onVaultPinChange,
  onCloudSignIn,
  onSaveVaultNow,
  onRestoreVaultNow,
  onStartRemoteLogin,
  onRemoteAction,
  onSaveConfig,
  onImportCookiesJson,
  onImportSessionId,
  onImportTokens,
}: Props) {
  const [form, setForm] = useState<BotConfig | null>(config);
  const [cookiesText, setCookiesText] = useState("");
  const [sessionIdText, setSessionIdText] = useState("");
  const [prTokenText, setPrTokenText] = useState("");
  const [igTokenText, setIgTokenText] = useState("");
  const [verifyTokens, setVerifyTokens] = useState(true);

  useEffect(() => {
    setForm(config);
  }, [config]);

  if (!form) {
    return (
      <div className="bg-white border border-slate-200 rounded-lg p-6 text-sm text-slate-500">
        جاري تحميل ملف الإعدادات...
      </div>
    );
  }

  const update = <K extends keyof BotConfig>(section: K, patch: Partial<BotConfig[K]>) => {
    setForm((prev) => {
      if (!prev) return prev;
      return { ...prev, [section]: { ...(prev[section] as object), ...(patch as object) } };
    });
  };

  return (
    <div className="space-y-6">
      <RemoteLoginPanel
        cookies={cookies}
        cloudSignedIn={cloudSignedIn}
        authReady={authReady}
        vaultMeta={vaultMeta}
        vaultPin={vaultPin}
        vaultLockedError={vaultLockedError}
        busyAction={busyAction}
        remoteActive={remoteActive}
        remoteSnapshot={remoteSnapshot}
        onVaultPinChange={onVaultPinChange}
        onCloudSignIn={onCloudSignIn}
        onSaveVaultNow={onSaveVaultNow}
        onRestoreVaultNow={onRestoreVaultNow}
        onStartRemoteLogin={onStartRemoteLogin}
        onRemoteAction={onRemoteAction}
      />

      {/* Config Form */}
      <form
        onSubmit={async (e) => {
          e.preventDefault();
          if (form) await onSaveConfig(form);
        }}
        className="bg-white border border-slate-200 rounded-lg p-6 space-y-6"
      >
        <div className="flex flex-wrap items-center justify-between gap-4 border-b border-slate-100 pb-4">
          <div>
            <h2 className="text-base font-semibold text-slate-900">إعدادات الحسابات والتشغيل (config.json)</h2>
            <p className="text-xs text-slate-500 mt-0.5">
              تُحفظ الإعدادات محلياً في <span className="font-mono-tabular">prsocial-bot/config.json</span> وتُستخدم في كل دورة تشغيل.
            </p>
          </div>
          <button
            type="submit"
            disabled={busyAction !== null}
            className="inline-flex items-center gap-2 px-4 py-2 text-xs font-semibold bg-slate-900 text-white rounded-md hover:bg-slate-800 disabled:opacity-50 transition-colors whitespace-nowrap shrink-0"
          >
            <Save className="w-3.5 h-3.5" />
            <span>حفظ الإعدادات</span>
          </button>
        </div>

        {/* PR.SOCIAL + Instagram */}
        <div className="grid grid-cols-1 md:grid-cols-2 gap-6">
          <div className="space-y-3">
            <h3 className="text-sm font-semibold text-slate-900">حساب PR.SOCIAL</h3>
            <div>
              <label className="block text-xs text-slate-600 mb-1">اسم المستخدم أو البريد الإلكتروني</label>
              <input
                type="text"
                dir="ltr"
                value={form.prsocial.username}
                onChange={(e) => update("prsocial", { username: e.target.value })}
                className="w-full px-3 py-2 text-xs border border-slate-300 rounded-md font-mono-tabular"
              />
            </div>
            <div>
              <label className="block text-xs text-slate-600 mb-1">كلمة المرور</label>
              <input
                type="password"
                dir="ltr"
                value={form.prsocial.password}
                onChange={(e) => update("prsocial", { password: e.target.value })}
                className="w-full px-3 py-2 text-xs border border-slate-300 rounded-md font-mono-tabular"
              />
            </div>
            <div>
              <label className="block text-xs text-slate-600 mb-1">سر المصادقة الثنائية (TOTP Secret - اختياري)</label>
              <input
                type="text"
                dir="ltr"
                value={form.prsocial.totp_secret}
                onChange={(e) => update("prsocial", { totp_secret: e.target.value })}
                placeholder="JBSWY3DPEHPK3PXP"
                className="w-full px-3 py-2 text-xs border border-slate-300 rounded-md font-mono-tabular"
              />
            </div>
          </div>

          <div className="space-y-3">
            <h3 className="text-sm font-semibold text-slate-900">حساب إنستجرام</h3>
            <div>
              <label className="block text-xs text-slate-600 mb-1">اسم مستخدم إنستجرام</label>
              <input
                type="text"
                dir="ltr"
                value={form.instagram.username}
                onChange={(e) => update("instagram", { username: e.target.value })}
                className="w-full px-3 py-2 text-xs border border-slate-300 rounded-md font-mono-tabular"
              />
            </div>
            <div>
              <label className="block text-xs text-slate-600 mb-1">كلمة مرور إنستجرام</label>
              <input
                type="password"
                dir="ltr"
                value={form.instagram.password}
                onChange={(e) => update("instagram", { password: e.target.value })}
                className="w-full px-3 py-2 text-xs border border-slate-300 rounded-md font-mono-tabular"
              />
            </div>
            <div className="grid grid-cols-2 gap-3">
              <div>
                <label className="block text-xs text-slate-600 mb-1">سر TOTP (اختياري)</label>
                <input
                  type="text"
                  dir="ltr"
                  value={form.instagram.totp_secret}
                  onChange={(e) => update("instagram", { totp_secret: e.target.value })}
                  className="w-full px-3 py-2 text-xs border border-slate-300 rounded-md font-mono-tabular"
                />
              </div>
              <div>
                <label className="block text-xs text-slate-600 mb-1">سقف المتابعات بالساعة</label>
                <input
                  type="number"
                  min={1}
                  max={120}
                  value={form.instagram.max_follows_per_hour}
                  onChange={(e) => update("instagram", { max_follows_per_hour: Number(e.target.value) })}
                  className="w-full px-3 py-2 text-xs border border-slate-300 rounded-md font-mono-tabular"
                />
              </div>
            </div>
          </div>
        </div>

        {/* Browser & Proxy + Runner */}
        <div className="grid grid-cols-1 md:grid-cols-2 gap-6 pt-4 border-t border-slate-100">
          <div className="space-y-3">
            <h3 className="text-sm font-semibold text-slate-900">المتصفح والبروكسي</h3>
            <div>
              <label className="block text-xs text-slate-600 mb-1">بروكسي سكني (اختياري — مهم لتخطي Cloudflare على السيرفرات)</label>
              <input
                type="text"
                dir="ltr"
                value={form.browser.proxy}
                onChange={(e) => update("browser", { proxy: e.target.value })}
                placeholder="http://user:pass@host:port"
                className="w-full px-3 py-2 text-xs border border-slate-300 rounded-md font-mono-tabular"
              />
            </div>
            <div className="grid grid-cols-2 gap-3 pt-1">
              <label className="flex items-center gap-2 text-xs text-slate-700 cursor-pointer">
                <input
                  type="checkbox"
                  checked={form.browser.headless}
                  onChange={(e) => update("browser", { headless: e.target.checked })}
                  className="rounded border-slate-300"
                />
                <span>تشغيل بالخلفية (Headless)</span>
              </label>
              <label className="flex items-center gap-2 text-xs text-slate-700 cursor-pointer">
                <input
                  type="checkbox"
                  checked={form.runner.wait_when_restricted}
                  onChange={(e) => update("runner", { wait_when_restricted: e.target.checked })}
                  className="rounded border-slate-300"
                />
                <span>انتظار رفع التقييد تلقائياً</span>
              </label>
            </div>
          </div>

          <div className="space-y-3">
            <h3 className="text-sm font-semibold text-slate-900">تنبيهات تيليجرام وضبط الإيقاع</h3>
            <div className="grid grid-cols-2 gap-3">
              <div>
                <label className="block text-xs text-slate-600 mb-1">Telegram Bot Token</label>
                <input
                  type="text"
                  dir="ltr"
                  value={form.notify.telegram_token}
                  onChange={(e) => update("notify", { telegram_token: e.target.value })}
                  className="w-full px-3 py-2 text-xs border border-slate-300 rounded-md font-mono-tabular"
                />
              </div>
              <div>
                <label className="block text-xs text-slate-600 mb-1">Telegram Chat ID</label>
                <input
                  type="text"
                  dir="ltr"
                  value={form.notify.telegram_chat_id}
                  onChange={(e) => update("notify", { telegram_chat_id: e.target.value })}
                  className="w-full px-3 py-2 text-xs border border-slate-300 rounded-md font-mono-tabular"
                />
              </div>
            </div>
            <div className="grid grid-cols-3 gap-3">
              <div>
                <label className="block text-xs text-slate-600 mb-1">أقل تأخير (ث)</label>
                <input
                  type="number"
                  min={1}
                  value={form.runner.delay_min_sec}
                  onChange={(e) => update("runner", { delay_min_sec: Number(e.target.value) })}
                  className="w-full px-3 py-2 text-xs border border-slate-300 rounded-md font-mono-tabular"
                />
              </div>
              <div>
                <label className="block text-xs text-slate-600 mb-1">أقصى تأخير (ث)</label>
                <input
                  type="number"
                  min={1}
                  value={form.runner.delay_max_sec}
                  onChange={(e) => update("runner", { delay_max_sec: Number(e.target.value) })}
                  className="w-full px-3 py-2 text-xs border border-slate-300 rounded-md font-mono-tabular"
                />
              </div>
              <div>
                <label className="block text-xs text-slate-600 mb-1">أقل مكافأة ($)</label>
                <input
                  type="number"
                  step="0.0001"
                  min={0}
                  value={form.runner.min_reward}
                  onChange={(e) => update("runner", { min_reward: Number(e.target.value) })}
                  className="w-full px-3 py-2 text-xs border border-slate-300 rounded-md font-mono-tabular"
                />
              </div>
            </div>
          </div>
        </div>
      </form>

      {/* Cookies Importer */}
      <div className="bg-white border border-slate-200 rounded-lg p-6 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h3 className="text-sm font-semibold text-slate-900">استيراد جلسات المتصفح (state/cookies.json)</h3>
            <p className="text-xs text-slate-500 mt-0.5">
              لتجاوز Cloudflare Turnstile وكابتشا إنستجرام على السيرفرات، استورد الكوكيز من متصفحك العادي.
            </p>
          </div>
          <div className="text-xs text-slate-600 flex items-center gap-2">
            <span>الحالة: <strong className="font-mono-tabular">{cookies.count} كوكي</strong></span>
            <span aria-hidden="true">·</span>
            <span className={cookies.hasPrSocial ? "text-emerald-700 font-medium" : "text-slate-500"}>
              PR.SOCIAL: {cookies.hasPrSocial ? "موجود" : "غير موجود"}
            </span>
            <span aria-hidden="true">·</span>
            <span className={cookies.hasInstagramSession ? "text-emerald-700 font-medium" : "text-slate-500"}>
              Instagram: {cookies.hasInstagramSession ? "موجود" : "غير موجود"}
            </span>
          </div>
        </div>

        <div className="border-b border-slate-100 pb-5 space-y-3">
          <div className="text-xs font-semibold text-slate-900">تسجيل الدخول وحفظ الجلسة بالتوكنات (PR.SOCIAL + Instagram)</div>
          <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
            <div>
              <label className="block text-xs text-slate-600 mb-1">توكن PR.SOCIAL (قيمة token)</label>
              <input
                type="text"
                dir="ltr"
                value={prTokenText}
                onChange={(e) => setPrTokenText(e.target.value)}
                placeholder="eyJhbGciOi..."
                className="w-full px-3 py-2 text-xs font-mono-tabular border border-slate-300 rounded-md"
              />
            </div>
            <div>
              <label className="block text-xs text-slate-600 mb-1">توكن إنستجرام (قيمة sessionid)</label>
              <input
                type="text"
                dir="ltr"
                value={igTokenText}
                onChange={(e) => setIgTokenText(e.target.value)}
                placeholder="11352732161%3A..."
                className="w-full px-3 py-2 text-xs font-mono-tabular border border-slate-300 rounded-md"
              />
            </div>
          </div>
          <div className="flex flex-wrap items-center justify-between gap-3">
            <label className="flex items-center gap-2 text-xs text-slate-700 cursor-pointer">
              <input
                type="checkbox"
                checked={verifyTokens}
                onChange={(e) => setVerifyTokens(e.target.checked)}
                className="rounded border-slate-300"
              />
              <span>التحقق من الجلسة في المتصفح وحفظها فوراً</span>
            </label>
            <button
              type="button"
              disabled={(!prTokenText.trim() && !igTokenText.trim()) || busyAction !== null}
              onClick={async () => {
                await onImportTokens(prTokenText.trim(), igTokenText.trim(), verifyTokens);
                setPrTokenText("");
                setIgTokenText("");
              }}
              className="px-4 py-2 text-xs font-semibold bg-slate-900 text-white rounded-md hover:bg-slate-800 disabled:opacity-50 whitespace-nowrap shrink-0"
            >
              {busyAction === "tokens" ? "جاري التحقق وحفظ الجلسة..." : "حفظ التوكنات وتثبيت الجلسة"}
            </button>
          </div>
        </div>

        <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
          <div className="space-y-2">
            <label className="block text-xs font-medium text-slate-700">تحديث سريع لكوكي Instagram sessionid فقط</label>
            <div className="flex gap-2">
              <input
                type="text"
                dir="ltr"
                value={sessionIdText}
                onChange={(e) => setSessionIdText(e.target.value)}
                placeholder="قيمة sessionid من DevTools"
                className="flex-1 min-w-0 px-3 py-2 text-xs font-mono-tabular border border-slate-300 rounded-md"
              />
              <button
                type="button"
                disabled={!sessionIdText.trim() || busyAction !== null}
                onClick={async () => {
                  await onImportSessionId(sessionIdText.trim());
                  setSessionIdText("");
                }}
                className="px-4 py-2 text-xs font-semibold bg-slate-900 text-white rounded-md hover:bg-slate-800 disabled:opacity-50 whitespace-nowrap shrink-0"
              >
                حفظ sessionid
              </button>
            </div>
          </div>

          <div className="space-y-2">
            <label className="block text-xs font-medium text-slate-700">أو الصق مصفوفة JSON كاملة للكوكيز (pr.social + instagram.com)</label>
            <textarea
              dir="ltr"
              rows={4}
              value={cookiesText}
              onChange={(e) => setCookiesText(e.target.value)}
              placeholder='[{"name":"token","value":"...","domain":".pr.social","path":"/","secure":true}]'
              className="w-full px-3 py-2 text-xs font-mono-tabular border border-slate-300 rounded-md"
            />
            <button
              type="button"
              disabled={!cookiesText.trim() || busyAction !== null}
              onClick={async () => {
                await onImportCookiesJson(cookiesText.trim());
                setCookiesText("");
              }}
              className="inline-flex items-center gap-2 px-4 py-2 text-xs font-semibold bg-white border border-slate-300 text-slate-800 rounded-md hover:bg-slate-50 disabled:opacity-50"
            >
              <Upload className="w-3.5 h-3.5" />
              <span>استيراد cookies.json</span>
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
