import { useEffect, useRef, useState, type MouseEvent } from "react";
import {
  Cloud,
  Download,
  Eye,
  EyeOff,
  Globe,
  Keyboard,
  KeyRound,
  Lock,
  Monitor,
  Play,
  RefreshCw,
  Save,
  Send,
  ShieldCheck,
  Upload,
} from "lucide-react";
import type { CookiesSummary, RemoteLoginSnapshot, SessionVaultMeta } from "../types";

export interface RemoteActionPayload {
  cmd:
    | "goto"
    | "click"
    | "type"
    | "key"
    | "scroll"
    | "fill_credentials"
    | "solve_robot"
    | "screenshot"
    | "save_and_close"
    | "close";
  target?: "prsocial" | "prsocial_login" | "instagram" | "instagram_login";
  x?: number;
  y?: number;
  text?: string;
  username?: string;
  password?: string;
  autoLogin?: boolean;
  submit?: boolean;
  key?: "Enter" | "Backspace" | "Tab" | "Escape" | "ArrowDown" | "ArrowUp" | "Delete";
  dy?: number;
  restartBot?: boolean;
}

interface Props {
  cookies: CookiesSummary;
  cloudSignedIn: boolean;
  authReady: boolean;
  vaultMeta: SessionVaultMeta | null;
  vaultPin: string;
  vaultLockedError: boolean;
  busyAction: string | null;
  remoteActive: boolean;
  remoteSnapshot: RemoteLoginSnapshot | null;
  onVaultPinChange: (pin: string) => void;
  onCloudSignIn: () => Promise<void>;
  onSaveVaultNow: () => Promise<void>;
  onRestoreVaultNow: () => Promise<void>;
  onStartRemoteLogin: (target: "prsocial" | "instagram") => Promise<void>;
  onRemoteAction: (payload: RemoteActionPayload) => Promise<void>;
}

export function RemoteLoginPanel({
  cookies,
  cloudSignedIn,
  authReady,
  vaultMeta,
  vaultPin,
  vaultLockedError,
  busyAction,
  remoteActive,
  remoteSnapshot,
  onVaultPinChange,
  onCloudSignIn,
  onSaveVaultNow,
  onRestoreVaultNow,
  onStartRemoteLogin,
  onRemoteAction,
}: Props) {
  const [typedText, setTypedText] = useState("");
  const [maskInput, setMaskInput] = useState(false);
  const [quickUser, setQuickUser] = useState("");
  const [quickPass, setQuickPass] = useState("");
  const [clickPulse, setClickPulse] = useState<{ xPct: number; yPct: number } | null>(null);
  const [tapPending, setTapPending] = useState(false);
  const pollBusyRef = useRef(false);
  const followUpTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const textInputRef = useRef<HTMLInputElement | null>(null);

  const liveHasPr = remoteActive && remoteSnapshot ? remoteSnapshot.hasPrSocial : cookies.hasPrSocial;
  const liveHasIg = remoteActive && remoteSnapshot ? remoteSnapshot.hasInstagramSession : cookies.hasInstagramSession;
  const liveCount = remoteActive && remoteSnapshot ? remoteSnapshot.cookieCount : cookies.count;

  useEffect(() => {
    if (!remoteActive) return;
    const timer = setInterval(() => {
      if (document.hidden || busyAction !== null || pollBusyRef.current) return;
      pollBusyRef.current = true;
      void onRemoteAction({ cmd: "screenshot" }).finally(() => {
        pollBusyRef.current = false;
      });
    }, 3000);
    return () => {
      clearInterval(timer);
      if (followUpTimerRef.current) clearTimeout(followUpTimerRef.current);
    };
  }, [remoteActive, busyAction, onRemoteAction]);

  // Sync mask mode when page focus switches between password and normal fields
  useEffect(() => {
    if (!remoteSnapshot?.focusedInput) return;
    setMaskInput(remoteSnapshot.focusedInputType === "password");
  }, [remoteSnapshot?.focusedInput, remoteSnapshot?.focusedInputType]);

  const handleViewportClick = async (e: MouseEvent<HTMLImageElement>) => {
    if (!remoteSnapshot || busyAction !== null) return;
    const rect = e.currentTarget.getBoundingClientRect();
    const relX = (e.clientX - rect.left) / Math.max(1, rect.width);
    const relY = (e.clientY - rect.top) / Math.max(1, rect.height);
    const x = Math.max(0, Math.min(remoteSnapshot.width - 1, Math.round(relX * remoteSnapshot.width)));
    const y = Math.max(0, Math.min(remoteSnapshot.height - 1, Math.round(relY * remoteSnapshot.height)));

    // Open mobile virtual keyboard synchronously inside the tap gesture when hitting a text/password field
    const pad = 12;
    const hitInput = (remoteSnapshot.inputRects || []).find(
      (r) => x >= r.x - pad && x <= r.x + r.w + pad && y >= r.y - pad && y <= r.y + r.h + pad
    );
    if (hitInput) {
      setMaskInput(hitInput.type === "password");
      textInputRef.current?.focus();
    }

    setClickPulse({
      xPct: Math.max(0, Math.min(100, relX * 100)),
      yPct: Math.max(0, Math.min(100, relY * 100)),
    });
    setTimeout(() => setClickPulse(null), 650);

    setTapPending(true);
    try {
      await onRemoteAction({ cmd: "click", x, y });
    } finally {
      setTapPending(false);
    }

    if (followUpTimerRef.current) clearTimeout(followUpTimerRef.current);
    followUpTimerRef.current = setTimeout(() => {
      if (!pollBusyRef.current) {
        pollBusyRef.current = true;
        void onRemoteAction({ cmd: "screenshot" }).finally(() => {
          pollBusyRef.current = false;
        });
      }
    }, 1000);
  };

  const handleSendText = async () => {
    const value = typedText;
    if (!value || busyAction !== null) return;
    setTypedText("");
    await onRemoteAction({ cmd: "type", text: value });
  };

  const handleFillCredentials = async (autoLogin = false) => {
    const username = quickUser.trim();
    const password = quickPass;
    if ((!username && !password) || busyAction !== null) return;
    setQuickUser("");
    setQuickPass("");
    await onRemoteAction({ cmd: "fill_credentials", username, password, autoLogin });
  };

  return (
    <div className="bg-white border border-slate-200 rounded-lg p-6 space-y-5">
      {/* Header & Connection Status */}
      <div className="flex flex-wrap items-start justify-between gap-4 border-b border-slate-100 pb-4">
        <div className="space-y-1">
          <div className="flex items-center gap-2">
            <ShieldCheck className="w-5 h-5 text-emerald-600 shrink-0" />
            <h2 className="text-base font-semibold text-slate-900">
              تسجيل الدخول الدائم والخزنة السحابية (PR.SOCIAL + Instagram)
            </h2>
          </div>
          <p className="text-xs text-slate-500">
            سجّل دخولك مباشرة داخل متصفح البوت ليتم حفظ الجلسات دائماً وتشفيرها في خزنتك السحابية واستعادتها تلقائياً عند إعادة تشغيل Render.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2 text-xs">
          <span
            className={`px-2.5 py-1 rounded border font-medium ${
              liveHasPr
                ? "bg-emerald-50 border-emerald-200 text-emerald-800"
                : "bg-amber-50 border-amber-200 text-amber-800"
            }`}
          >
            PR.SOCIAL: {liveHasPr ? "متصل" : "غير مسجل"}
          </span>
          <span
            className={`px-2.5 py-1 rounded border font-medium ${
              liveHasIg
                ? "bg-emerald-50 border-emerald-200 text-emerald-800"
                : "bg-amber-50 border-amber-200 text-amber-800"
            }`}
          >
            Instagram: {liveHasIg ? "متصل" : "غير مسجل"}
          </span>
          <span className="px-2.5 py-1 rounded border border-slate-200 bg-slate-50 text-slate-700 font-mono-tabular">
            {liveCount} كوكي
          </span>
        </div>
      </div>

      {/* Cloud Vault Controls */}
      <div className="bg-slate-50 border border-slate-200 rounded-lg p-4 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-2 text-xs font-semibold text-slate-900">
            <Cloud className="w-4 h-4 text-slate-600 shrink-0" />
            <span>خزنة الجلسات السحابية المشفّرة (AES-GCM 256)</span>
          </div>
          <div className="text-xs text-slate-600">
            {!cloudSignedIn ? (
              <span className="text-amber-700 font-medium">اربط حساب Google لتثبيت الجلسات تلقائياً</span>
            ) : vaultLockedError ? (
              <span className="text-red-700 font-medium">مقفلة برمز — أدخل الرمز لاستعادتها</span>
            ) : vaultMeta?.exists ? (
              <span className="text-emerald-700 font-medium">
                محفوظة سحابياً ({vaultMeta.cookieCount} كوكي · PR {vaultMeta.hasPrSocial ? "✓" : "✕"} · IG{" "}
                {vaultMeta.hasInstagramSession ? "✓" : "✕"})
              </span>
            ) : (
              <span className="text-slate-500">لا توجد نسخة محفوظة بعد</span>
            )}
          </div>
        </div>

        <div className="flex flex-col md:flex-row items-stretch md:items-center gap-2.5">
          <div className="relative flex-1 min-w-0">
            <Lock className="w-3.5 h-3.5 text-slate-400 absolute right-3 top-1/2 -translate-y-1/2 pointer-events-none" />
            <input
              type="password"
              dir="ltr"
              value={vaultPin}
              onChange={(e) => onVaultPinChange(e.target.value)}
              placeholder="رمز حماية إضافي اختياري للخزنة (اتركه فارغاً للتشفير التلقائي)"
              className="w-full pr-8 pl-3 py-2 text-xs bg-white border border-slate-300 rounded-md font-mono-tabular"
            />
          </div>

          {!cloudSignedIn ? (
            <button
              type="button"
              disabled={!authReady || busyAction !== null}
              onClick={onCloudSignIn}
              className="inline-flex items-center justify-center gap-2 px-4 py-2 text-xs font-semibold bg-slate-900 text-white rounded-md hover:bg-slate-800 disabled:opacity-50 whitespace-nowrap shrink-0"
            >
              <Cloud className="w-3.5 h-3.5" />
              <span>ربط حساب Google للخزنة</span>
            </button>
          ) : (
            <div className="flex flex-wrap items-center gap-2 shrink-0">
              <button
                type="button"
                disabled={busyAction !== null || (!cookies.hasPrSocial && !cookies.hasInstagramSession)}
                onClick={onSaveVaultNow}
                className="inline-flex items-center gap-1.5 px-3.5 py-2 text-xs font-semibold bg-slate-900 text-white rounded-md hover:bg-slate-800 disabled:opacity-50 whitespace-nowrap shrink-0"
              >
                <Upload className="w-3.5 h-3.5" />
                <span>{busyAction === "vault-save" ? "جاري الحفظ..." : "حفظ بالخزنة الآن"}</span>
              </button>
              <button
                type="button"
                disabled={busyAction !== null || !vaultMeta?.exists}
                onClick={onRestoreVaultNow}
                className="inline-flex items-center gap-1.5 px-3.5 py-2 text-xs font-medium bg-white border border-slate-300 text-slate-800 rounded-md hover:bg-slate-100 disabled:opacity-50 whitespace-nowrap shrink-0"
              >
                <Download className="w-3.5 h-3.5" />
                <span>{busyAction === "vault-restore" ? "جاري الاستعادة..." : "استعادة من الخزنة"}</span>
              </button>
            </div>
          )}
        </div>
      </div>

      {/* Live Browser Launch / Interactive Canvas */}
      {!remoteActive ? (
        <div className="border border-dashed border-slate-300 rounded-lg p-5 bg-slate-50/60 flex flex-col md:flex-row md:items-center justify-between gap-4">
          <div className="space-y-1">
            <div className="flex items-center gap-2 text-sm font-semibold text-slate-900">
              <Monitor className="w-4 h-4 text-slate-700 shrink-0" />
              <span>متصفح تسجيل الدخول الحي داخل السيرفر</span>
            </div>
            <p className="text-xs text-slate-600 leading-relaxed">
              تظهر لك شاشة متصفح البوت الحقيقي لتسجيل الدخول في PR.SOCIAL وإنستجرام وتخطي أي تحقق مرة واحدة، دون استخراج كوكيز يدوياً. يتوقف البوت مؤقتاً أثناء الجلسة ثم يعود للعمل فور الحفظ.
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2 shrink-0">
            <button
              type="button"
              disabled={busyAction !== null}
              onClick={() => onStartRemoteLogin("prsocial")}
              className="inline-flex items-center gap-2 px-4 py-2 text-xs font-semibold bg-slate-900 text-white rounded-md hover:bg-slate-800 disabled:opacity-50 whitespace-nowrap shrink-0"
            >
              <Globe className="w-3.5 h-3.5" />
              <span>{busyAction === "remote-start" ? "جاري فتح المتصفح..." : "فتح دخول PR.SOCIAL"}</span>
            </button>
            <button
              type="button"
              disabled={busyAction !== null}
              onClick={() => onStartRemoteLogin("instagram")}
              className="inline-flex items-center gap-2 px-4 py-2 text-xs font-semibold bg-white border border-slate-300 text-slate-900 rounded-md hover:bg-slate-100 disabled:opacity-50 whitespace-nowrap shrink-0"
            >
              <KeyRound className="w-3.5 h-3.5" />
              <span>فتح دخول Instagram</span>
            </button>
          </div>
        </div>
      ) : (
        <div className="border border-slate-300 rounded-lg overflow-hidden bg-slate-950">
          {/* Toolbar */}
          <div className="bg-slate-900 text-slate-100 px-3 py-2.5 flex flex-wrap items-center justify-between gap-2 border-b border-slate-800">
            <div className="flex flex-wrap items-center gap-1.5">
              <button
                type="button"
                disabled={busyAction !== null}
                onClick={() => onRemoteAction({ cmd: "goto", target: "prsocial" })}
                className="px-2.5 py-1 text-xs font-medium bg-slate-800 hover:bg-slate-700 rounded text-white disabled:opacity-50"
              >
                PR.SOCIAL
              </button>
              <button
                type="button"
                disabled={busyAction !== null}
                onClick={() => onRemoteAction({ cmd: "goto", target: "prsocial_login" })}
                className="px-2.5 py-1 text-xs font-medium bg-slate-800/70 hover:bg-slate-700 rounded text-slate-200 disabled:opacity-50"
              >
                دخول PR
              </button>
              <button
                type="button"
                disabled={busyAction !== null}
                onClick={() => onRemoteAction({ cmd: "goto", target: "instagram" })}
                className="px-2.5 py-1 text-xs font-medium bg-slate-800 hover:bg-slate-700 rounded text-white disabled:opacity-50"
              >
                Instagram
              </button>
              <button
                type="button"
                disabled={busyAction !== null}
                onClick={() => onRemoteAction({ cmd: "goto", target: "instagram_login" })}
                className="px-2.5 py-1 text-xs font-medium bg-slate-800/70 hover:bg-slate-700 rounded text-slate-200 disabled:opacity-50"
              >
                دخول IG
              </button>
              <button
                type="button"
                disabled={busyAction !== null}
                onClick={() => onRemoteAction({ cmd: "screenshot" })}
                className="inline-flex items-center gap-1 px-2.5 py-1 text-xs bg-slate-800 hover:bg-slate-700 rounded text-slate-200 disabled:opacity-50"
                title="تحديث اللقطة"
              >
                <RefreshCw className="w-3 h-3" />
                <span>تحديث</span>
              </button>
              <button
                type="button"
                disabled={busyAction !== null}
                onClick={() => onRemoteAction({ cmd: "scroll", dy: -320 })}
                className="px-2 py-1 text-xs bg-slate-800 hover:bg-slate-700 rounded text-slate-200 disabled:opacity-50"
              >
                ↑
              </button>
              <button
                type="button"
                disabled={busyAction !== null}
                onClick={() => onRemoteAction({ cmd: "scroll", dy: 320 })}
                className="px-2 py-1 text-xs bg-slate-800 hover:bg-slate-700 rounded text-slate-200 disabled:opacity-50"
              >
                ↓
              </button>
              <button
                type="button"
                disabled={busyAction !== null}
                onClick={() => onRemoteAction({ cmd: "solve_robot", submit: false })}
                className="inline-flex items-center gap-1 px-2.5 py-1 text-xs font-medium bg-amber-600 hover:bg-amber-500 rounded text-white disabled:opacity-50"
                title="محاولة حل تحقق Cloudflare تلقائياً"
              >
                <ShieldCheck className="w-3 h-3" />
                <span>{busyAction === "remote-robot" ? "جاري التحقق..." : "حل أنا لست روبوتاً"}</span>
              </button>
            </div>

            <div className="flex flex-wrap items-center gap-2">
              <button
                type="button"
                disabled={busyAction !== null}
                onClick={() => onRemoteAction({ cmd: "save_and_close", restartBot: false })}
                className="inline-flex items-center gap-1.5 px-3 py-1 text-xs font-semibold bg-emerald-600 hover:bg-emerald-500 text-white rounded disabled:opacity-50"
              >
                <Save className="w-3.5 h-3.5" />
                <span>حفظ الجلسة وإغلاق</span>
              </button>
              <button
                type="button"
                disabled={busyAction !== null}
                onClick={() => onRemoteAction({ cmd: "save_and_close", restartBot: true })}
                className="inline-flex items-center gap-1.5 px-3 py-1 text-xs font-semibold bg-indigo-600 hover:bg-indigo-500 text-white rounded disabled:opacity-50"
              >
                <Play className="w-3.5 h-3.5" />
                <span>حفظ وتشغيل 24/7</span>
              </button>
            </div>
          </div>

          {/* URL Strip */}
          <div className="bg-slate-900/80 px-3 py-1.5 border-b border-slate-800 flex flex-wrap items-center justify-between gap-2 text-[11px] text-slate-300">
            <code dir="ltr" className="truncate font-mono-tabular">
              {remoteSnapshot?.url || "about:blank"}
            </code>
            <span className="text-slate-400 shrink-0">
              {tapPending
                ? "جاري تنفيذ النقرة..."
                : remoteSnapshot?.focusedInput
                ? `حقل نشط (${remoteSnapshot.focusedInputType === "password" ? "كلمة المرور" : "نص"}): اكتب في الشريط بالأسفل`
                : "انقر على الحقل في الشاشة ليفتح الكيبورد مباشرة"}
            </span>
          </div>

          {/* Interactive Browser Screenshot */}
          <div className="relative bg-black flex items-center justify-center">
            {remoteSnapshot?.image ? (
              <>
                <img
                  src={remoteSnapshot.image}
                  alt="شاشة متصفح تسجيل الدخول الحي"
                  onClick={handleViewportClick}
                  className="w-full max-w-[800px] aspect-[10/7] object-contain cursor-crosshair select-none"
                  draggable={false}
                />
                {clickPulse && (
                  <span
                    className="pointer-events-none absolute w-5 h-5 -translate-x-1/2 -translate-y-1/2 rounded-full border-2 border-emerald-400 bg-emerald-400/20"
                    style={{ left: `${clickPulse.xPct}%`, top: `${clickPulse.yPct}%` }}
                  />
                )}
              </>
            ) : (
              <div className="py-24 text-xs text-slate-400">جاري تحميل شاشة المتصفح...</div>
            )}
          </div>

          {/* Keyboard / Text Input Controls */}
          <div className="bg-slate-900 p-3 border-t border-slate-800 space-y-3">
            <div className="flex flex-col sm:flex-row gap-2">
              <div className="relative flex-1 min-w-0">
                <input
                  ref={textInputRef}
                  type={maskInput ? "password" : "text"}
                  dir="ltr"
                  value={typedText}
                  onChange={(e) => setTypedText(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter") {
                      e.preventDefault();
                      void handleSendText();
                    }
                  }}
                  placeholder={
                    remoteSnapshot?.focusedInput
                      ? `اكتب ${remoteSnapshot.focusedInputType === "password" ? "كلمة المرور" : "البريد أو النص"} ثم اضغط إرسال...`
                      : "انقر على حقل الكتابة في الشاشة ثم اكتب النص هنا واضغط إرسال..."
                  }
                  className="w-full pr-3 pl-9 py-2 text-xs bg-slate-950 text-white border border-slate-700 rounded-md font-mono-tabular focus:outline-none focus:border-emerald-400"
                />
                <button
                  type="button"
                  onClick={() => setMaskInput((v) => !v)}
                  className="absolute left-2.5 top-1/2 -translate-y-1/2 text-slate-400 hover:text-white"
                  title={maskInput ? "إظهار النص" : "إخفاء النص"}
                >
                  {maskInput ? <Eye className="w-3.5 h-3.5" /> : <EyeOff className="w-3.5 h-3.5" />}
                </button>
              </div>
              <div className="flex items-center gap-2 shrink-0">
                <button
                  type="button"
                  onClick={() => textInputRef.current?.focus()}
                  className="inline-flex items-center justify-center gap-1.5 px-3 py-2 text-xs font-medium bg-slate-800 hover:bg-slate-700 text-slate-200 rounded-md whitespace-nowrap"
                  title="إظهار الكيبورد"
                >
                  <Keyboard className="w-3.5 h-3.5" />
                  <span>الكيبورد</span>
                </button>
                <button
                  type="button"
                  disabled={!typedText || busyAction !== null}
                  onClick={handleSendText}
                  className="inline-flex items-center justify-center gap-1.5 px-4 py-2 text-xs font-semibold bg-emerald-600 hover:bg-emerald-500 text-white rounded-md disabled:opacity-50 whitespace-nowrap"
                >
                  <Send className="w-3.5 h-3.5" />
                  <span>إرسال النص</span>
                </button>
              </div>
            </div>

            {/* Mobile-first Quick Fill for Email/Username + Password */}
            <div className="pt-2 border-t border-slate-800 space-y-2">
              <div className="text-[11px] text-slate-300 font-medium">
                تعبئة سريعة لحقول تسجيل الدخول (يكتب الإيميل وكلمة السر في الصفحة بضغطة واحدة):
              </div>
              <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-2">
                <input
                  type="text"
                  dir="ltr"
                  autoComplete="username"
                  value={quickUser}
                  onChange={(e) => setQuickUser(e.target.value)}
                  placeholder="البريد الإلكتروني أو اسم المستخدم"
                  className="px-3 py-1.5 text-xs bg-slate-950 text-white border border-slate-700 rounded-md font-mono-tabular focus:outline-none focus:border-slate-400"
                />
                <input
                  type="password"
                  dir="ltr"
                  autoComplete="current-password"
                  value={quickPass}
                  onChange={(e) => setQuickPass(e.target.value)}
                  placeholder="كلمة المرور"
                  className="px-3 py-1.5 text-xs bg-slate-950 text-white border border-slate-700 rounded-md font-mono-tabular focus:outline-none focus:border-slate-400"
                />
                <button
                  type="button"
                  disabled={(!quickUser.trim() && !quickPass) || busyAction !== null}
                  onClick={() => handleFillCredentials(false)}
                  className="inline-flex items-center justify-center gap-1.5 px-3 py-1.5 text-xs font-medium bg-slate-800 hover:bg-slate-700 text-white rounded-md disabled:opacity-50 whitespace-nowrap"
                >
                  <span>{busyAction === "remote-fill" ? "جاري التعبئة..." : "ملء الحقول فقط"}</span>
                </button>
                <button
                  type="button"
                  disabled={(!quickUser.trim() && !quickPass) || busyAction !== null}
                  onClick={() => handleFillCredentials(true)}
                  className="inline-flex items-center justify-center gap-1.5 px-3 py-1.5 text-xs font-semibold bg-indigo-600 hover:bg-indigo-500 text-white rounded-md disabled:opacity-50 whitespace-nowrap"
                >
                  <span>{busyAction === "remote-fill" ? "جاري الدخول..." : "تعبئة + تحقق + دخول"}</span>
                </button>
              </div>
              <p className="text-[11px] text-slate-400">
                ملاحظة: إذا رفضت حماية Cloudflare عنوان السيرفر عند دخول PR.SOCIAL، سجّل دخولك من متصفح هاتفك والصق قيمة التوكن في خانة التوكنات بالأسفل ليتم تثبيتها سحابياً فوراً.
              </p>
            </div>

            <div className="flex flex-wrap items-center gap-1.5 text-[11px]">
              <span className="text-slate-400 ml-1">مفاتيح سريعة:</span>
              {(["Enter", "Tab", "Backspace", "Escape"] as const).map((k) => (
                <button
                  key={k}
                  type="button"
                  disabled={busyAction !== null}
                  onClick={() => onRemoteAction({ cmd: "key", key: k })}
                  className="px-2.5 py-1 bg-slate-800 hover:bg-slate-700 text-slate-200 rounded font-mono-tabular disabled:opacity-50"
                >
                  {k}
                </button>
              ))}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
