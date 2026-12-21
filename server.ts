import express from "express";
import fs from "fs";
import path from "path";
import { spawn, spawnSync } from "child_process";
import type { ChildProcess } from "child_process";
import { fileURLToPath } from "url";
import { GoogleGenAI } from "@google/genai";

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);

const PORT = Number(process.env.PORT || 3000);
const BOT_DIR = path.resolve(__dirname, "prsocial-bot");
const BOT_SRC = path.join(BOT_DIR, "src");
const CONFIG_PATH = path.join(BOT_DIR, "config.json");
const CONFIG_EXAMPLE_PATH = path.join(BOT_DIR, "config.example.json");
const STATE_DIR = path.join(BOT_DIR, "state");
const STATUS_PATH = path.join(STATE_DIR, "status.json");
const LEDGER_PATH = path.join(STATE_DIR, "ledger.sqlite3");
const COOKIES_PATH = path.join(STATE_DIR, "cookies.json");
const SESSIONID_PATH = path.join(STATE_DIR, "instagram.sessionid");
const CODE_PATH = path.join(STATE_DIR, "code.txt");
const LOG_PATH = path.join(STATE_DIR, "all_day.log");
const SUPERVISOR_META_PATH = path.join(STATE_DIR, "supervisor.json");

interface SupervisorState {
  desiredRunning: boolean;
  dryRun: boolean;
  running: boolean;
  pid: number | null;
  startedAt: number | null;
  restarts: number;
  lastExitCode: number | null;
  lastError: string;
}

const supervisor: {
  desiredRunning: boolean;
  dryRun: boolean;
  child: ChildProcess | null;
  spawning: boolean;
  pid: number | null;
  startedAt: number | null;
  restarts: number;
  lastExitCode: number | null;
  lastError: string;
  restartTimer: NodeJS.Timeout | null;
  logBuffer: string[];
} = {
  desiredRunning: false,
  dryRun: false,
  child: null,
  spawning: false,
  pid: null,
  startedAt: null,
  restarts: 0,
  lastExitCode: null,
  lastError: "",
  restartTimer: null,
  logBuffer: [],
};

interface RemoteLoginSnapshot {
  image: string;
  url: string;
  width: number;
  height: number;
  cookieCount: number;
  hasPrSocial: boolean;
  hasInstagramSession: boolean;
  inputRects?: Array<Record<string, unknown>>;
  focusedInput?: boolean;
  focusedInputType?: string;
  focusedInputLabel?: string;
}

const remoteLogin: {
  child: ChildProcess | null;
  startLock: Promise<unknown> | null;
  snapshot: RemoteLoginSnapshot | null;
  lastError: string;
  idleTimer: NodeJS.Timeout | null;
  queue: Promise<unknown>;
  stdoutBuf: string;
  waiter: { resolve: (val: Record<string, unknown>) => void; reject: (err: Error) => void; timer: NodeJS.Timeout } | null;
} = {
  child: null,
  startLock: null,
  snapshot: null,
  lastError: "",
  idleTimer: null,
  queue: Promise.resolve(),
  stdoutBuf: "",
  waiter: null,
};

function ensureDirsAndConfig(): void {
  fs.mkdirSync(STATE_DIR, { recursive: true });
  if (!fs.existsSync(CONFIG_PATH) && fs.existsSync(CONFIG_EXAMPLE_PATH)) {
    fs.copyFileSync(CONFIG_EXAMPLE_PATH, CONFIG_PATH);
  }
}

function cleanCookieToken(val: string | undefined, prefix: string): string {
  let s = String(val || "").trim();
  if (s.startsWith(prefix)) s = s.slice(prefix.length).trim();
  return s;
}

function updateInstagramSessionId(rawId: string): boolean {
  const cleanId = cleanCookieToken(rawId, "sessionid=");
  if (!cleanId) return false;
  fs.mkdirSync(STATE_DIR, { recursive: true });
  let existing: Array<Record<string, unknown>> = [];
  if (fs.existsSync(COOKIES_PATH)) {
    try {
      const parsed = JSON.parse(fs.readFileSync(COOKIES_PATH, "utf8"));
      if (Array.isArray(parsed)) existing = parsed;
    } catch {
      existing = [];
    }
  }
  existing = existing.filter(
    (c) => !(c.name === "sessionid" && String(c.domain || "").includes("instagram"))
  );
  const entry = {
    name: "sessionid",
    value: cleanId,
    domain: ".instagram.com",
    path: "/",
    httpOnly: true,
    secure: true,
    sameSite: "Lax",
  };
  existing.push(entry);
  fs.writeFileSync(COOKIES_PATH, JSON.stringify(existing, null, 2), { mode: 0o600 });
  fs.writeFileSync(SESSIONID_PATH, JSON.stringify([entry], null, 2), { mode: 0o600 });
  return true;
}

function bootstrapFromEnv(): void {
  ensureDirsAndConfig();

  const envProxy = String(process.env.PRBOT_PROXY || "").trim();
  const envIgUser = String(process.env.PRBOT_IG_USERNAME || "").trim();
  const envIgPass = String(process.env.PRBOT_IG_PASSWORD || "").trim();
  const envIgTotp = String(process.env.PRBOT_IG_TOTP_SECRET || "").trim();
  const envPrUser = String(process.env.PRBOT_PR_USERNAME || "").trim();
  const envPrPass = String(process.env.PRBOT_PR_PASSWORD || "").trim();
  const envTgToken = String(process.env.PRBOT_TELEGRAM_TOKEN || "").trim();
  const envTgChatId = String(process.env.PRBOT_TELEGRAM_CHAT_ID || "").trim();

  if (envProxy || envIgUser || envIgPass || envIgTotp || envPrUser || envPrPass || envTgToken || envTgChatId) {
    const cfg = getConfigData();
    const browser = (cfg.browser || {}) as Record<string, unknown>;
    const ig = (cfg.instagram || {}) as Record<string, unknown>;
    const pr = (cfg.prsocial || {}) as Record<string, unknown>;
    const notify = (cfg.notify || {}) as Record<string, unknown>;
    const patch: Record<string, unknown> = {};

    if (envProxy && !String(browser.proxy || "").trim()) {
      patch.browser = { proxy: envProxy };
    }
    const igPatch: Record<string, unknown> = {};
    if (envIgUser && !String(ig.username || "").trim()) igPatch.username = envIgUser;
    if (envIgPass && !String(ig.password || "").trim()) igPatch.password = envIgPass;
    if (envIgTotp && !String(ig.totp_secret || "").trim()) igPatch.totp_secret = envIgTotp;
    if (Object.keys(igPatch).length > 0) patch.instagram = igPatch;

    const prPatch: Record<string, unknown> = {};
    if (envPrUser && !String(pr.username || "").trim()) prPatch.username = envPrUser;
    if (envPrPass && !String(pr.password || "").trim()) prPatch.password = envPrPass;
    if (Object.keys(prPatch).length > 0) patch.prsocial = prPatch;

    const tgPatch: Record<string, unknown> = {};
    if (envTgToken && !String(notify.telegram_token || "").trim()) tgPatch.telegram_token = envTgToken;
    if (envTgChatId && !String(notify.telegram_chat_id || "").trim()) tgPatch.telegram_chat_id = envTgChatId;
    if (Object.keys(tgPatch).length > 0) patch.notify = tgPatch;

    if (Object.keys(patch).length > 0) {
      const merged = deepMerge(cfg, patch);
      fs.writeFileSync(CONFIG_PATH, JSON.stringify(merged, null, 2), "utf8");
      appendLogLine("env-bootstrap: seeded configuration from environment variables");
    }
  }

  const envPr = cleanCookieToken(process.env.PRBOT_PR_TOKEN, "token=");
  const envIg = cleanCookieToken(process.env.PRBOT_IG_SESSIONID, "sessionid=");
  if (!envPr && !envIg) return;

  let existing: Array<Record<string, unknown>> = [];
  if (fs.existsSync(COOKIES_PATH)) {
    try {
      const parsed = JSON.parse(fs.readFileSync(COOKIES_PATH, "utf8"));
      if (Array.isArray(parsed)) existing = parsed;
    } catch {
      existing = [];
    }
  }

  const hasPr = existing.some(
    (c) => String(c.domain || "").includes("pr.social") && Boolean(c.value)
  );
  const hasIg = existing.some(
    (c) => String(c.name || "") === "sessionid" && String(c.domain || "").includes("instagram") && Boolean(c.value)
  );

  let changed = false;
  if (envPr && !hasPr) {
    existing = existing.filter(
      (c) => !(c.name === "token" && String(c.domain || "").includes("pr.social"))
    );
    existing.push({
      name: "token",
      value: envPr,
      domain: ".pr.social",
      path: "/",
      httpOnly: false,
      secure: true,
      sameSite: "Lax",
    });
    changed = true;
  }

  if (envIg && !hasIg) {
    existing = existing.filter(
      (c) => !(c.name === "sessionid" && String(c.domain || "").includes("instagram"))
    );
    const igEntry = {
      name: "sessionid",
      value: envIg,
      domain: ".instagram.com",
      path: "/",
      httpOnly: true,
      secure: true,
      sameSite: "Lax",
    };
    existing.push(igEntry);
    if (!fs.existsSync(SESSIONID_PATH)) {
      fs.writeFileSync(SESSIONID_PATH, JSON.stringify([igEntry], null, 2), { mode: 0o600 });
    }
    changed = true;
  }

  if (changed) {
    fs.writeFileSync(COOKIES_PATH, JSON.stringify(existing, null, 2), { mode: 0o600 });
    appendLogLine(`env-bootstrap: seeded session tokens (pr=${Boolean(envPr && !hasPr)}, ig=${Boolean(envIg && !hasIg)})`);
  }
}

function appendLogLine(line: string): void {
  const clean = line.replace(/\r$/, "");
  if (!clean) return;
  supervisor.logBuffer.push(clean);
  if (supervisor.logBuffer.length > 300) {
    supervisor.logBuffer.splice(0, supervisor.logBuffer.length - 300);
  }
  try {
    fs.mkdirSync(STATE_DIR, { recursive: true });
    fs.appendFileSync(LOG_PATH, clean + "\n", "utf8");
  } catch {
    // ignore disk log errors
  }
}

function saveSupervisorMeta(): void {
  try {
    fs.mkdirSync(STATE_DIR, { recursive: true });
    fs.writeFileSync(
      SUPERVISOR_META_PATH,
      JSON.stringify(
        {
          desiredRunning: supervisor.desiredRunning,
          dryRun: supervisor.dryRun,
          restarts: supervisor.restarts,
        },
        null,
        2
      ),
      "utf8"
    );
  } catch {
    // ignore
  }
}

function loadSupervisorMeta(): { desiredRunning: boolean; dryRun: boolean; restarts: number } {
  try {
    if (fs.existsSync(SUPERVISOR_META_PATH)) {
      const parsed = JSON.parse(fs.readFileSync(SUPERVISOR_META_PATH, "utf8"));
      return {
        desiredRunning: Boolean(parsed.desiredRunning),
        dryRun: Boolean(parsed.dryRun),
        restarts: Number(parsed.restarts || 0),
      };
    }
  } catch {
    // ignore
  }
  return { desiredRunning: false, dryRun: false, restarts: 0 };
}

function readJsonSafe<T>(filePath: string, fallback: T): T {
  try {
    if (!fs.existsSync(filePath)) return fallback;
    return JSON.parse(fs.readFileSync(filePath, "utf8")) as T;
  } catch {
    return fallback;
  }
}

function deepMerge(target: Record<string, unknown>, patch: Record<string, unknown>): Record<string, unknown> {
  const out: Record<string, unknown> = { ...target };
  for (const [k, v] of Object.entries(patch || {})) {
    if (v && typeof v === "object" && !Array.isArray(v) && out[k] && typeof out[k] === "object" && !Array.isArray(out[k])) {
      out[k] = deepMerge(out[k] as Record<string, unknown>, v as Record<string, unknown>);
    } else {
      out[k] = v;
    }
  }
  return out;
}

function getConfigData(): Record<string, unknown> {
  ensureDirsAndConfig();
  const base = readJsonSafe<Record<string, unknown>>(CONFIG_EXAMPLE_PATH, {});
  const cur = readJsonSafe<Record<string, unknown>>(CONFIG_PATH, {});
  return deepMerge(base, cur);
}

function validateConfig(cfg: Record<string, unknown>): string[] {
  const problems: string[] = [];
  const pr = (cfg.prsocial || {}) as Record<string, unknown>;
  const ig = (cfg.instagram || {}) as Record<string, unknown>;
  const ck = readCookiesSummary();
  if (!pr.username && !ck.hasPrSocial) problems.push("اسم مستخدم PR.SOCIAL فارغ (أو أدخل توكن PR)");
  if (!pr.password && !ck.hasPrSocial) problems.push("كلمة مرور PR.SOCIAL فارغة (أو أدخل توكن PR)");
  if (!ig.username && !ck.hasInstagramSession) problems.push("اسم مستخدم إنستجرام فارغ (أو أدخل توكن إنستجرام)");
  if (!ig.password && !ck.hasInstagramSession) problems.push("كلمة مرور إنستجرام فارغة (أو أدخل توكن إنستجرام)");
  return problems;
}

function readCookiesSummary(): {
  exists: boolean;
  count: number;
  hasPrSocial: boolean;
  hasInstagramSession: boolean;
  updatedAt: string | null;
} {
  try {
    if (!fs.existsSync(COOKIES_PATH)) {
      return {
        exists: false,
        count: 0,
        hasPrSocial: false,
        hasInstagramSession: fs.existsSync(SESSIONID_PATH),
        updatedAt: null,
      };
    }
    const stat = fs.statSync(COOKIES_PATH);
    const raw = JSON.parse(fs.readFileSync(COOKIES_PATH, "utf8"));
    const list: Array<Record<string, unknown>> = Array.isArray(raw) ? raw : Array.isArray(raw?.cookies) ? raw.cookies : [];
    const hasPrSocial = list.some((c) => String(c.domain || "").includes("pr.social") && Boolean(c.value));
    const hasIgCookie = list.some((c) => String(c.name || "") === "sessionid" && String(c.domain || "").includes("instagram") && Boolean(c.value));
    return {
      exists: true,
      count: list.length,
      hasPrSocial,
      hasInstagramSession: hasIgCookie || fs.existsSync(SESSIONID_PATH),
      updatedAt: stat.mtime.toISOString(),
    };
  } catch {
    return { exists: false, count: 0, hasPrSocial: false, hasInstagramSession: false, updatedAt: null };
  }
}

function runPythonHelper(code: string, args: string[] = [], timeoutMs = 15000): { ok: boolean; stdout: string; stderr: string; status: number | null } {
  const res = spawnSync("python3", ["-c", code, ...args], {
    cwd: BOT_DIR,
    env: { ...process.env, PYTHONPATH: BOT_SRC },
    encoding: "utf8",
    timeout: timeoutMs,
  });
  return {
    ok: res.status === 0,
    stdout: res.stdout || "",
    stderr: res.stderr || "",
    status: res.status,
  };
}

let cachedEnvCheck: { checkedAt: number; pythonOk: boolean; playwrightOk: boolean; requestsOk: boolean; chromiumPath: string } | null = null;

function checkEnvironment(force = false): { pythonOk: boolean; playwrightOk: boolean; requestsOk: boolean; chromiumPath: string } {
  if (!force && supervisor.child && cachedEnvCheck) {
    return cachedEnvCheck;
  }
  const now = Date.now();
  const ttlMs = cachedEnvCheck?.playwrightOk && cachedEnvCheck?.chromiumPath ? 600_000 : 60_000;
  if (!force && cachedEnvCheck && now - cachedEnvCheck.checkedAt < ttlMs) {
    return cachedEnvCheck;
  }
  const res = runPythonHelper(
    `
import json, sys
out = {"pythonOk": True, "playwrightOk": False, "requestsOk": False, "chromiumPath": ""}
try:
    import playwright
    out["playwrightOk"] = True
except Exception:
    pass
try:
    import requests
    out["requestsOk"] = True
except Exception:
    pass
try:
    from prbot.browser import find_chromium
    out["chromiumPath"] = find_chromium() or ""
except Exception:
    pass
print(json.dumps(out))
`,
    [],
    8000
  );
  if (res.ok) {
    try {
      const parsed = JSON.parse(res.stdout.trim());
      cachedEnvCheck = { checkedAt: now, ...parsed };
      return cachedEnvCheck!;
    } catch {
      // fall through
    }
  }
  return { pythonOk: false, playwrightOk: false, requestsOk: false, chromiumPath: "" };
}

type LedgerSnapshot = {
  stats: { total: number; completed: number; failed: number; reviewing: number; rejected: number; skipped: number; earned: number; pending: number };
  recent: Array<Record<string, unknown>>;
};

let cachedLedger: { mtimeMs: number; size: number; checkedAt: number; data: LedgerSnapshot } | null = null;

function readLedgerSnapshot(): LedgerSnapshot {
  const empty: LedgerSnapshot = {
    stats: { total: 0, completed: 0, failed: 0, reviewing: 0, rejected: 0, skipped: 0, earned: 0, pending: 0 },
    recent: [],
  };
  if (!fs.existsSync(LEDGER_PATH)) return empty;
  if (remoteLogin.child) {
    return cachedLedger ? cachedLedger.data : empty;
  }
  const now = Date.now();
  try {
    const st = fs.statSync(LEDGER_PATH);
    const minCheckMs = supervisor.child ? 30_000 : 10_000;
    if (
      cachedLedger &&
      ((cachedLedger.mtimeMs === st.mtimeMs && cachedLedger.size === st.size) || now - cachedLedger.checkedAt < minCheckMs)
    ) {
      return cachedLedger.data;
    }
    const res = runPythonHelper(
      `
import json, sys
from prbot.ledger import Ledger
l = Ledger(sys.argv[1])
print(json.dumps({"stats": l.stats(), "recent": l.recent(40)}, ensure_ascii=False))
l.close()
`,
      [LEDGER_PATH],
      5000
    );
    if (res.ok) {
      const parsed = JSON.parse(res.stdout.trim()) as LedgerSnapshot;
      cachedLedger = { mtimeMs: st.mtimeMs, size: st.size, checkedAt: now, data: parsed };
      return parsed;
    }
  } catch {
    // ignore read errors
  }
  return cachedLedger ? cachedLedger.data : empty;
}

function readLogTail(maxLines = 150): string[] {
  try {
    if (!fs.existsSync(LOG_PATH)) {
      return supervisor.logBuffer.slice(-maxLines);
    }
    const st = fs.statSync(LOG_PATH);
    const maxBytes = 65_536;
    let content = "";
    if (st.size <= maxBytes) {
      content = fs.readFileSync(LOG_PATH, "utf8");
    } else {
      const fd = fs.openSync(LOG_PATH, "r");
      try {
        const buf = Buffer.allocUnsafe(maxBytes);
        const bytesRead = fs.readSync(fd, buf, 0, maxBytes, st.size - maxBytes);
        content = buf.subarray(0, bytesRead).toString("utf8");
      } finally {
        fs.closeSync(fd);
      }
    }
    const lines = content.split(/\r?\n/).filter(Boolean);
    return lines.slice(-maxLines);
  } catch {
    return supervisor.logBuffer.slice(-maxLines);
  }
}

function killProcessTree(proc: ChildProcess | null | undefined, signal: NodeJS.Signals = "SIGTERM"): void {
  if (!proc) return;
  const pid = proc.pid;
  if (pid && pid > 0) {
    try {
      process.kill(-pid, signal);
      return;
    } catch {
      // fallback to direct kill when not group leader
    }
  }
  try {
    proc.kill(signal);
  } catch {
    // ignore
  }
}

function getDescendantPids(rootPid: number | null | undefined): Set<number> {
  const keep = new Set<number>([process.pid]);
  if (!rootPid || rootPid <= 0) return keep;
  keep.add(rootPid);
  try {
    const childrenMap = new Map<number, number[]>();
    for (const entry of fs.readdirSync("/proc")) {
      if (!/^\d+$/.test(entry)) continue;
      const pid = Number(entry);
      try {
        const stat = fs.readFileSync(`/proc/${pid}/stat`, "utf8");
        const rparen = stat.lastIndexOf(")");
        if (rparen === -1) continue;
        const fields = stat.slice(rparen + 2).split(" ");
        const ppid = Number(fields[1]);
        if (Number.isFinite(ppid)) {
          const list = childrenMap.get(ppid) || [];
          list.push(pid);
          childrenMap.set(ppid, list);
        }
      } catch {
        // ignore exited process
      }
    }
    const queue = [rootPid];
    while (queue.length > 0) {
      const cur = queue.shift()!;
      for (const ch of childrenMap.get(cur) || []) {
        if (!keep.has(ch)) {
          keep.add(ch);
          queue.push(ch);
        }
      }
    }
  } catch {
    // non-Linux host
  }
  return keep;
}

async function reapOrphanBrowsers(): Promise<void> {
  if (!fs.existsSync("/proc")) return;
  const activeKeep = new Set<number>([
    ...getDescendantPids(supervisor.child?.pid),
    ...getDescendantPids(remoteLogin.child?.pid),
  ]);
  const targets: number[] = [];
  try {
    for (const entry of fs.readdirSync("/proc")) {
      if (!/^\d+$/.test(entry)) continue;
      const pid = Number(entry);
      if (activeKeep.has(pid)) continue;
      try {
        const cmdline = fs.readFileSync(`/proc/${pid}/cmdline`, "utf8").replace(/\0/g, " ");
        if (
          cmdline.includes("chrome-headless-shell") ||
          cmdline.includes("chrome-linux") ||
          cmdline.includes("playwright/driver") ||
          cmdline.includes("prbot.remote_login") ||
          cmdline.includes("prbot.cli")
        ) {
          targets.push(pid);
        }
      } catch {
        // ignore
      }
    }
  } catch {
    return;
  }
  if (targets.length === 0) return;
  appendLogLine(`memory-guard: reaping ${targets.length} orphan browser/bot process(es)`);
  for (const pid of targets) {
    try {
      process.kill(pid, "SIGTERM");
    } catch {
      // ignore
    }
  }
  await new Promise((r) => setTimeout(r, 350));
  for (const pid of targets) {
    try {
      process.kill(pid, "SIGKILL");
    } catch {
      // already exited
    }
  }
}

function clearStaleBrowserLock(): void {
  const browserLock = path.join(STATE_DIR, "browser", "SingletonLock");
  try {
    if (fs.lstatSync(browserLock).isSymbolicLink() || fs.existsSync(browserLock)) {
      fs.unlinkSync(browserLock);
    }
  } catch {
    // ignore
  }
}

function parseCgroupStatMap(statPath: string): Record<string, number> {
  const out: Record<string, number> = {};
  try {
    const raw = fs.readFileSync(statPath, "utf8");
    for (const line of raw.split(/\r?\n/)) {
      const parts = line.trim().split(/\s+/);
      if (parts.length >= 2) {
        const val = Number(parts[1]);
        if (Number.isFinite(val)) out[parts[0]] = val;
      }
    }
  } catch {
    // ignore
  }
  return out;
}

function readContainerMemoryMb(): { workingSetMb: number; anonMb: number } | null {
  try {
    // cgroup v2: working_set = memory.current - inactive_file (reclaimable page cache does NOT cause OOM)
    if (fs.existsSync("/sys/fs/cgroup/memory.current")) {
      const cur = Number(fs.readFileSync("/sys/fs/cgroup/memory.current", "utf8").trim());
      if (Number.isFinite(cur) && cur > 0) {
        const stats = parseCgroupStatMap("/sys/fs/cgroup/memory.stat");
        const inactiveFile = Number(stats.inactive_file || 0);
        const anon = Number(stats.anon || 0);
        const wsBytes = Math.max(0, cur - inactiveFile);
        return {
          workingSetMb: Math.round(wsBytes / (1024 * 1024)),
          anonMb: Math.round(anon / (1024 * 1024)),
        };
      }
    }
    // cgroup v1 fallback
    if (fs.existsSync("/sys/fs/cgroup/memory/memory.usage_in_bytes")) {
      const cur = Number(fs.readFileSync("/sys/fs/cgroup/memory/memory.usage_in_bytes", "utf8").trim());
      if (Number.isFinite(cur) && cur > 0) {
        const stats = parseCgroupStatMap("/sys/fs/cgroup/memory/memory.stat");
        const inactiveFile = Number(stats.total_inactive_file ?? stats.inactive_file ?? 0);
        const anon = Number(stats.total_rss ?? stats.rss ?? 0);
        const wsBytes = Math.max(0, cur - inactiveFile);
        return {
          workingSetMb: Math.round(wsBytes / (1024 * 1024)),
          anonMb: Math.round(anon / (1024 * 1024)),
        };
      }
    }
  } catch {
    // ignore non-cgroup environments
  }
  return null;
}

let highMemoryStreak = 0;

async function spawnBotCycle(): Promise<void> {
  if (!supervisor.desiredRunning) return;
  if (supervisor.child || supervisor.spawning || remoteLogin.child || remoteLogin.startLock) return;

  supervisor.spawning = true;
  try {
    ensureDirsAndConfig();
    await reapOrphanBrowsers();
    if (!supervisor.desiredRunning || supervisor.child || remoteLogin.child || remoteLogin.startLock) return;
    clearStaleBrowserLock();

    // Rotate Chromium cleanly every 12 tasks by default to keep RSS comfortably below 512MB
    const cycleTasks = Math.max(0, Number(process.env.PRBOT_CYCLE_TASKS ?? 12) || 12);
  const useWorkerApi = Boolean((process.env.PR_SOCIAL_API_KEY || "").trim());
  const workerMode = (process.env.PR_SOCIAL_MODE || "batch").trim();
  const args = useWorkerApi
    ? [
        "run_worker.py",
        "--config",
        CONFIG_PATH,
        "--mode",
        workerMode,
        "--max-tasks",
        String(cycleTasks),
      ]
    : [
        "-m",
        "prbot.cli",
        "--config",
        CONFIG_PATH,
        "--log-level",
        "INFO",
        "run",
        "--max-duration-min",
        "0",
        "--max-tasks",
        String(cycleTasks),
        "--verify-timeout",
        "150",
      ];
  if (supervisor.dryRun) {
    args.push("--dry-run");
  }

  appendLogLine(`=== ${new Date().toISOString()} supervisor: starting ${useWorkerApi ? "Worker API v1 (" + workerMode + ")" : "legacy browser"} cycle (maxTasks=${cycleTasks}, dryRun=${supervisor.dryRun}) ===`);
  const child = spawn("python3", args, {
    cwd: BOT_DIR,
    detached: true,
    env: {
      ...process.env,
      PYTHONPATH: BOT_SRC,
      PYTHONUNBUFFERED: "1",
      PYTHONOPTIMIZE: "1",
      NODE_OPTIONS: "--max-old-space-size=40",
    },
    stdio: ["ignore", "pipe", "pipe"],
  });

  supervisor.child = child;
  supervisor.pid = child.pid ?? null;
  supervisor.startedAt = Date.now();
  supervisor.lastError = "";

  const handleChunk = (buf: Buffer) => {
    const lines = buf.toString("utf8").split(/\r?\n/);
    for (const line of lines) {
      if (line.trim()) appendLogLine(line);
    }
  };

  child.stdout?.on("data", handleChunk);
  child.stderr?.on("data", handleChunk);

  child.on("error", (err) => {
    supervisor.lastError = err.message;
    appendLogLine(`supervisor: process error: ${err.message}`);
  });

  child.on("exit", (code, signal) => {
    killProcessTree(child, "SIGKILL");
    supervisor.child = null;
    supervisor.pid = null;
    supervisor.lastExitCode = code;
    appendLogLine(`=== ${new Date().toISOString()} supervisor: cycle ended (code=${code}, signal=${signal || "none"}) ===`);

    if (supervisor.desiredRunning) {
      if (code !== 0) {
        supervisor.restarts += 1;
        saveSupervisorMeta();
      }
      const delayMs = code === 3 ? 20_000 : 5_000;
      appendLogLine(
        code === 0
          ? `supervisor: clean browser rotation — starting next cycle in ${Math.round(delayMs / 1000)}s`
          : `supervisor: auto-restarting in ${Math.round(delayMs / 1000)}s (restart #${supervisor.restarts})`
      );
      if (supervisor.restartTimer) clearTimeout(supervisor.restartTimer);
      supervisor.restartTimer = setTimeout(() => {
        supervisor.restartTimer = null;
        void spawnBotCycle();
      }, delayMs);
    }
  });
  } finally {
    supervisor.spawning = false;
  }
}

function startSupervisor(dryRun = false): void {
  supervisor.desiredRunning = true;
  supervisor.dryRun = dryRun;
  saveSupervisorMeta();
  if (supervisor.restartTimer) {
    clearTimeout(supervisor.restartTimer);
    supervisor.restartTimer = null;
  }
  if (!supervisor.child && !supervisor.spawning) {
    void spawnBotCycle();
  }
}

function stopSupervisor(): void {
  supervisor.desiredRunning = false;
  saveSupervisorMeta();
  if (supervisor.restartTimer) {
    clearTimeout(supervisor.restartTimer);
    supervisor.restartTimer = null;
  }
  if (supervisor.child) {
    const proc = supervisor.child;
    appendLogLine(`=== ${new Date().toISOString()} supervisor: stopping bot (SIGTERM) ===`);
    killProcessTree(proc, "SIGTERM");
    setTimeout(() => {
      if (supervisor.child === proc) {
        killProcessTree(proc, "SIGKILL");
      }
    }, 3500);
  }
}

function getSupervisorState(): SupervisorState {
  return {
    desiredRunning: supervisor.desiredRunning,
    dryRun: supervisor.dryRun,
    running: Boolean(supervisor.child),
    pid: supervisor.pid,
    startedAt: supervisor.startedAt,
    restarts: supervisor.restarts,
    lastExitCode: supervisor.lastExitCode,
    lastError: supervisor.lastError,
  };
}

function resetRemoteIdleTimer(): void {
  if (remoteLogin.idleTimer) clearTimeout(remoteLogin.idleTimer);
  remoteLogin.idleTimer = setTimeout(() => {
    void stopRemoteLogin(true);
  }, 240_000);
}

function clearRemoteIdleTimer(): void {
  if (remoteLogin.idleTimer) {
    clearTimeout(remoteLogin.idleTimer);
    remoteLogin.idleTimer = null;
  }
}

function sendRemoteCommand(payload: Record<string, unknown>, timeoutMs = 25_000): Promise<Record<string, unknown>> {
  const run = remoteLogin.queue.then(
    () =>
      new Promise<Record<string, unknown>>((resolve, reject) => {
        const proc = remoteLogin.child;
        if (!proc || !proc.stdin || !proc.stdin.writable) {
          reject(new Error("جلسة المتصفح الحي غير مفتوحة"));
          return;
        }
        resetRemoteIdleTimer();
        const timer = setTimeout(() => {
          if (remoteLogin.waiter?.timer === timer) {
            remoteLogin.waiter = null;
          }
          reject(new Error("انتهت مهلة الاستجابة من المتصفح الحي"));
        }, timeoutMs);
        remoteLogin.waiter = { resolve, reject, timer };
        proc.stdin.write(JSON.stringify(payload) + "\n", "utf8");
      })
  );
  remoteLogin.queue = run.catch(() => {});
  return run;
}

async function stopRemoteLogin(save = true): Promise<void> {
  clearRemoteIdleTimer();
  const proc = remoteLogin.child;
  if (!proc) {
    remoteLogin.snapshot = null;
    remoteLogin.stdoutBuf = "";
    await reapOrphanBrowsers();
    return;
  }
  try {
    if (save && proc.stdin?.writable) {
      await sendRemoteCommand({ cmd: "save_and_close" }, 4500).catch(() => {});
    }
  } catch {
    // ignore
  }
  if (remoteLogin.child === proc) {
    killProcessTree(proc, "SIGTERM");
    const deadline = Date.now() + 2500;
    while (remoteLogin.child === proc && Date.now() < deadline) {
      await new Promise((r) => setTimeout(r, 100));
    }
    if (remoteLogin.child === proc) {
      killProcessTree(proc, "SIGKILL");
      remoteLogin.child = null;
    }
  }
  remoteLogin.snapshot = null;
  remoteLogin.stdoutBuf = "";
  await reapOrphanBrowsers();
  clearStaleBrowserLock();
}

async function waitForSupervisorExit(timeoutMs = 4500): Promise<void> {
  stopSupervisor();
  const deadline = Date.now() + timeoutMs;
  while (supervisor.child && Date.now() < deadline) {
    await new Promise((r) => setTimeout(r, 120));
  }
  if (supervisor.child) {
    killProcessTree(supervisor.child, "SIGKILL");
    supervisor.child = null;
    supervisor.pid = null;
  }
  await reapOrphanBrowsers();
  clearStaleBrowserLock();
}

function updateSnapshotFromPayload(res: Record<string, unknown>): void {
  if (typeof res.image === "string" && res.image.startsWith("data:image/")) {
    remoteLogin.snapshot = {
      image: res.image,
      url: String(res.url || ""),
      width: Number(res.width || 800),
      height: Number(res.height || 560),
      cookieCount: Number(res.cookieCount || 0),
      hasPrSocial: Boolean(res.hasPrSocial),
      hasInstagramSession: Boolean(res.hasInstagramSession),
      inputRects: Array.isArray(res.inputRects) ? (res.inputRects as Array<Record<string, unknown>>) : [],
      focusedInput: Boolean(res.focusedInput),
      focusedInputType: String(res.focusedInputType || ""),
      focusedInputLabel: String(res.focusedInputLabel || ""),
    };
  }
}

async function startRemoteLogin(target: string): Promise<Record<string, unknown>> {
  while (remoteLogin.startLock) {
    await remoteLogin.startLock.catch(() => {});
  }
  const allowedTargets = new Set(["prsocial", "prsocial_login", "instagram", "instagram_login"]);
  const safeTarget = allowedTargets.has(target) ? target : "prsocial";

  let unlock!: () => void;
  remoteLogin.startLock = new Promise<void>((r) => {
    unlock = r;
  });

  try {
    await stopRemoteLogin(true);
    await reapOrphanBrowsers();
    ensureDirsAndConfig();
    clearStaleBrowserLock();

    remoteLogin.lastError = "";
    remoteLogin.stdoutBuf = "";
    remoteLogin.snapshot = null;

  const args = ["-m", "prbot.remote_login", "--config", CONFIG_PATH, "--target", safeTarget];
  const proc = spawn("python3", args, {
    cwd: BOT_DIR,
    detached: true,
    env: {
      ...process.env,
      PYTHONPATH: BOT_SRC,
      PYTHONUNBUFFERED: "1",
      PYTHONOPTIMIZE: "1",
      NODE_OPTIONS: "--max-old-space-size=40",
    },
    stdio: ["pipe", "pipe", "pipe"],
  });
  remoteLogin.child = proc;
  appendLogLine(`remote-login: started browser session (pid=${proc.pid ?? "?"} target=${safeTarget})`);

  const readyPromise = new Promise<Record<string, unknown>>((resolve, reject) => {
    const timer = setTimeout(() => {
      if (remoteLogin.waiter?.timer === timer) {
        remoteLogin.waiter = null;
      }
      reject(new Error(remoteLogin.lastError || "تعذر تشغيل متصفح تسجيل الدخول خلال 45 ثانية"));
    }, 45_000);
    remoteLogin.waiter = { resolve, reject, timer };
  });

  proc.stdout?.on("data", (chunk: Buffer) => {
    remoteLogin.stdoutBuf += chunk.toString("utf8");
    const lines = remoteLogin.stdoutBuf.split(/\r?\n/);
    remoteLogin.stdoutBuf = lines.pop() ?? "";
    for (const rawLine of lines) {
      const line = rawLine.trim();
      if (!line) continue;
      let parsed: Record<string, unknown> | null = null;
      try {
        parsed = JSON.parse(line) as Record<string, unknown>;
      } catch {
        continue;
      }
      if (parsed && remoteLogin.waiter) {
        const w = remoteLogin.waiter;
        remoteLogin.waiter = null;
        clearTimeout(w.timer);
        if (parsed.ok === false && !parsed.ready) {
          w.reject(new Error(String(parsed.error || "خطأ من المتصفح الحي")));
        } else {
          updateSnapshotFromPayload(parsed);
          w.resolve(parsed);
        }
      }
    }
  });

  proc.stderr?.on("data", (chunk: Buffer) => {
    const msg = chunk.toString("utf8").trim();
    if (msg) {
      remoteLogin.lastError = msg.slice(-300);
      appendLogLine(`remote-login stderr: ${msg.slice(0, 240)}`);
    }
  });

  proc.on("exit", (code) => {
    killProcessTree(proc, "SIGKILL");
    if (remoteLogin.child === proc) {
      remoteLogin.child = null;
      remoteLogin.snapshot = null;
      remoteLogin.stdoutBuf = "";
    }
    clearRemoteIdleTimer();
    if (remoteLogin.waiter) {
      const w = remoteLogin.waiter;
      remoteLogin.waiter = null;
      clearTimeout(w.timer);
      w.reject(new Error(remoteLogin.lastError || `أغلق المتصفح الحي (code=${code})`));
    }
    appendLogLine(`remote-login: session closed (code=${code})`);
  });

    resetRemoteIdleTimer();
    return await readyPromise;
  } finally {
    remoteLogin.startLock = null;
    unlock();
  }
}

// Watchdog every 20s: keeps memory under Render's 512MB limit, reaps orphan browsers, restarts crashed cycles, and recovers hung jobs
setInterval(() => {
  void reapOrphanBrowsers();

  const mem = readContainerMemoryMb();
  if (mem !== null && mem.workingSetMb >= 472) {
    highMemoryStreak += 1;
    appendLogLine(`memory-guard: high working-set (${mem.workingSetMb}MB, anon=${mem.anonMb}MB / 512MB) [${highMemoryStreak}/2]`);
    if (highMemoryStreak >= 2 && supervisor.child && supervisor.desiredRunning && !remoteLogin.child) {
      highMemoryStreak = 0;
      appendLogLine(`memory-guard: proactively rotating bot browser to prevent OOM (${mem.workingSetMb}MB)`);
      killProcessTree(supervisor.child, "SIGTERM");
      setTimeout(() => {
        if (supervisor.child) killProcessTree(supervisor.child, "SIGKILL");
      }, 2000);
      return;
    }
  } else {
    highMemoryStreak = 0;
  }

  if (remoteLogin.child || remoteLogin.startLock) return;
  if (!supervisor.desiredRunning) return;
  if (!supervisor.child && !supervisor.spawning && !supervisor.restartTimer) {
    appendLogLine(`supervisor watchdog: process missing while enabled, restarting`);
    void spawnBotCycle();
    return;
  }
  if (supervisor.child && supervisor.startedAt && Date.now() - supervisor.startedAt > 150_000) {
    try {
      const mtimeMs = fs.existsSync(STATUS_PATH) ? fs.statSync(STATUS_PATH).mtimeMs : supervisor.startedAt;
      if (Date.now() - mtimeMs > 360_000) {
        appendLogLine(`supervisor hang-watchdog: status unchanged for >6m, killing hung process for clean restart`);
        killProcessTree(supervisor.child, "SIGKILL");
        clearStaleBrowserLock();
      }
    } catch {
      // ignore stat errors
    }
  }
}, 20_000);

// Optional self-keepalive ping when RENDER_EXTERNAL_URL / PRBOT_KEEPALIVE_URL / APP_URL is configured
setInterval(() => {
  const baseUrl = String(
    process.env.PRBOT_KEEPALIVE_URL || process.env.RENDER_EXTERNAL_URL || ""
  ).trim().replace(/\/+$/, "");
  if (!baseUrl) return;
  fetch(`${baseUrl}/api/health`, { signal: AbortSignal.timeout(5000) }).catch(() => {});
}, 9 * 60_000);

// Remote Telegram control listener (works even when user closes their phone/browser)
let tgOffset = 0;
let tgPolling = false;
async function pollTelegramCommands(): Promise<void> {
  if (tgPolling) return;
  const cfg = getConfigData();
  const notify = (cfg.notify || {}) as Record<string, unknown>;
  const token = String(notify.telegram_token || process.env.PRBOT_TELEGRAM_TOKEN || "").trim();
  const chatId = String(notify.telegram_chat_id || process.env.PRBOT_TELEGRAM_CHAT_ID || "").trim();
  if (!token || !chatId) return;

  tgPolling = true;
  const reply = async (text: string) => {
    await fetch(`https://api.telegram.org/bot${token}/sendMessage`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ chat_id: chatId, text }),
      signal: AbortSignal.timeout(8000),
    }).catch(() => {});
  };

  try {
    const res = await fetch(
      `https://api.telegram.org/bot${token}/getUpdates?offset=${tgOffset}&timeout=1&limit=10`,
      { signal: AbortSignal.timeout(6000) }
    );
    if (!res.ok) return;
    const data = (await res.json()) as { ok?: boolean; result?: Array<{ update_id: number; message?: { chat?: { id?: number | string }; text?: string } }> };
    if (!data.ok || !Array.isArray(data.result)) return;

    for (const upd of data.result) {
      tgOffset = Math.max(tgOffset, Number(upd.update_id || 0) + 1);
      const msg = upd.message;
      if (!msg || String(msg.chat?.id ?? "") !== chatId) continue;
      const rawText = String(msg.text || "").trim();
      const parts = rawText.split(/\s+/);
      const cmd = (parts[0] || "").toLowerCase();
      if (cmd === "/status" || cmd === "/stats") {
        const st = readJsonSafe<Record<string, unknown>>(STATUS_PATH, {});
        const led = readLedgerSnapshot().stats;
        const attempted = led.completed + led.reviewing + led.failed + led.rejected;
        const rate = attempted > 0 ? Math.round(((led.completed + led.reviewing) / attempted) * 100) : 100;
        const uptimeMin = supervisor.startedAt ? Math.round((Date.now() - supervisor.startedAt) / 60000) : 0;
        await reply(
          `الحالة: ${supervisor.child ? "يعمل 24/7" : "متوقف"} (${uptimeMin} د | إعادة: ${supervisor.restarts})\n` +
          `الوضع: ${String(st.state || "-")} (${String(st.reason || "-")})\n` +
          `منفذة: ${led.completed} | مراجعة: ${led.reviewing} | فشل: ${led.failed}\n` +
          `نسبة النجاح: ${rate}% | آخر حساب: ${String(st.last_task || "-")}\n` +
          `الأرباح: $${led.earned.toFixed(4)} (معلّق: $${led.pending.toFixed(4)})`
        );
      } else if (cmd === "/sessionid") {
        const val = parts.slice(1).join(" ").trim();
        if (!val) {
          await reply("الاستخدام:\n/sessionid ضع_قيمة_الكوكي_هنا");
        } else if (updateInstagramSessionId(val)) {
          appendLogLine("telegram: updated instagram sessionid in state/cookies.json");
          await reply("✅ تم تحديث جلسة إنستجرام (sessionid) وسيلتقطها البوت فوراً.");
        } else {
          await reply("⚠️ قيمة sessionid غير صالحة.");
        }
      } else if (cmd === "/start") {
        const problems = validateConfig(cfg);
        if (problems.length > 0) {
          await reply(`تعذر التشغيل: ${problems.join(" · ")}`);
        } else {
          if (remoteLogin.child) await stopRemoteLogin(true);
          startSupervisor(false);
          await reply("تم تشغيل البوت في الخلفية 24/7.");
        }
      } else if (cmd === "/stop") {
        stopSupervisor();
        await reply("تم إيقاف البوت.");
      } else if (cmd === "/restart") {
        const wasDry = supervisor.dryRun;
        if (remoteLogin.child) await stopRemoteLogin(true);
        stopSupervisor();
        setTimeout(() => startSupervisor(wasDry), 2500);
        await reply("جاري إعادة تشغيل دورة المتصفح...");
      } else if (cmd === "/help") {
        await reply(
          "أوامر التحكم عن بُعد:\n" +
          "/status - حالة البوت الآن\n" +
          "/stats - الإحصائيات ونسبة النجاح\n" +
          "/sessionid <value> - تجديد جلسة إنستجرام فوراً\n" +
          "/start - تشغيل 24/7\n" +
          "/stop - إيقاف\n" +
          "/restart - إعادة تشغيل المتصفح"
        );
      }
    }
  } catch {
    // ignore transient Telegram network errors
  } finally {
    tgPolling = false;
  }
}
setInterval(() => {
  void pollTelegramCommands();
}, 15_000);

async function notifyTelegramStartup(): Promise<void> {
  const cfg = getConfigData();
  const notify = (cfg.notify || {}) as Record<string, unknown>;
  const token = String(notify.telegram_token || process.env.PRBOT_TELEGRAM_TOKEN || "").trim();
  const chatId = String(notify.telegram_chat_id || process.env.PRBOT_TELEGRAM_CHAT_ID || "").trim();
  if (!token || !chatId) return;
  await fetch(`https://api.telegram.org/bot${token}/sendMessage`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      chat_id: chatId,
      text: "🚀 PR.SOCIAL Pro يعمل الآن في الخلفية 24/7. أرسل /status للمتابعة أو /help للأوامر.",
    }),
    signal: AbortSignal.timeout(8000),
  }).catch(() => {});
}

async function startServer() {
  bootstrapFromEnv();
  const savedMeta = loadSupervisorMeta();
  supervisor.restarts = savedMeta.restarts;
  const shouldAutoStart = savedMeta.desiredRunning || process.env.PRBOT_AUTO_START === "true";

  const app = express();
  app.use(express.json({ limit: "2mb" }));

  app.get(["/api/health", "/healthz", "/ping"], (_req, res) => {
    const key = String(process.env.GEMINI_API_KEY || "").trim();
    res.json({
      ok: true,
      running: Boolean(supervisor.child),
      desiredRunning: supervisor.desiredRunning,
      uptimeSec: Math.round(process.uptime()),
      aiFallbackAvailable: Boolean(key && key !== "MY_GEMINI_API_KEY"),
    });
  });

  app.get("/api/overview", (_req, res) => {
    const cfg = getConfigData();
    const env = checkEnvironment(false);
    const statusJson = readJsonSafe<Record<string, unknown> | null>(STATUS_PATH, null);
    const ledger = readLedgerSnapshot();
    const cookies = readCookiesSummary();
    const problems = validateConfig(cfg);
    res.json({
      env,
      configProblems: problems,
      cookies,
      status: statusJson,
      ledger,
      supervisor: getSupervisorState(),
      awaitingCodeFile: fs.existsSync(CODE_PATH),
      logs: readLogTail(140),
    });
  });

  app.get("/api/logs", (req, res) => {
    const limit = Math.min(500, Math.max(20, Number(req.query.limit || 200)));
    res.json({ lines: readLogTail(limit) });
  });

  app.post("/api/ai/analyze-sequence", async (_req, res) => {
    const apiKey = String(process.env.GEMINI_API_KEY || "").trim();
    if (!apiKey || apiKey === "MY_GEMINI_API_KEY") {
      res.status(400).json({
        error: "مفتاح GEMINI_API_KEY غير مضبوط في Settings > Secrets أو متغيرات البيئة على Render.",
      });
      return;
    }

    try {
      const statusJson = readJsonSafe<Record<string, unknown> | null>(STATUS_PATH, null);
      const ledger = readLedgerSnapshot();
      const recentLogs = readLogTail(60)
        .map((line) => line.replace(/(sessionid|token|password|cookie)\s*[:=]\s*\S+/gi, "[redacted]"))
        .join("\n");

      const ai = new GoogleGenAI({
        apiKey,
        httpOptions: { headers: { "User-Agent": "aistudio-build" } },
      });

      const interaction = await ai.interactions.create({
        model: "gemini-4-hydrogen",
        store: false,
        system_instruction:
          "You are an expert operations engineer analyzing an automated PR.SOCIAL + Instagram task bot. " +
          "Expected strict execution sequence: 1) /tasks -> pick highest-reward task -> press 'بدء' -> capture IG link; " +
          "2) open single IG tab -> execute Follow/Like -> close IG tab; " +
          "3) return to PR.SOCIAL ('مواصلة' or /my-tasks 'قيد التنفيذ') -> click 'التحقق من متابعتي'; " +
          "4) if 'قيد المراجعة', click 'المهمة التالية' without waiting 60 minutes. " +
          "Reply in clear, concise Arabic JSON explaining the observed sequence and exact next action.",
        input: JSON.stringify({
          supervisor: getSupervisorState(),
          status: statusJson,
          stats: ledger.stats,
          recentTasks: ledger.recent.slice(0, 8),
          recentLogs,
        }),
        generation_config: { thinking_level: "low" },
        response_format: {
          type: "text",
          mime_type: "application/json",
          schema: {
            type: "object",
            properties: {
              headline: { type: "string", description: "Short Arabic title of current sequence state." },
              stepsOrder: { type: "string", description: "Concise Arabic trace of observed task steps in order." },
              rootCause: { type: "string", description: "Arabic diagnosis of any bottleneck, stall, or confirmation." },
              nextAction: { type: "string", description: "Exact recommended Arabic action for the user." },
              recommendedCommand: {
                type: "string",
                enum: ["none", "resume", "reconcile", "doctor", "restart", "update_sessionid"],
              },
            },
            required: ["headline", "stepsOrder", "rootCause", "nextAction", "recommendedCommand"],
          },
        },
      });

      const rawText = String(interaction.output_text || "").trim();
      const parsed = JSON.parse(rawText || "{}") as Record<string, unknown>;
      res.json({
        ok: true,
        analysis: {
          headline: String(parsed.headline || "تحليل تسلسل المهام").slice(0, 200),
          stepsOrder: String(parsed.stepsOrder || "").slice(0, 1000),
          rootCause: String(parsed.rootCause || "").slice(0, 800),
          nextAction: String(parsed.nextAction || "").slice(0, 500),
          recommendedCommand: String(parsed.recommendedCommand || "none"),
          engineState: String(statusJson?.state || (supervisor.child ? "running" : "idle")).slice(0, 64),
        },
      });
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err);
      res.status(502).json({ error: `تعذر إتمام تحليل Gemini: ${msg}` });
    }
  });

  app.get("/api/config", (_req, res) => {
    res.json(getConfigData());
  });

  app.post("/api/config", (req, res) => {
    try {
      const incoming = req.body as Record<string, unknown>;
      if (!incoming || typeof incoming !== "object") {
        res.status(400).json({ error: "صيغة الإعدادات غير صالحة" });
        return;
      }
      const current = getConfigData();
      const merged = deepMerge(current, incoming);
      fs.writeFileSync(CONFIG_PATH, JSON.stringify(merged, null, 2), "utf8");
      res.json({ ok: true, config: merged, problems: validateConfig(merged) });
    } catch (err) {
      res.status(500).json({ error: err instanceof Error ? err.message : "فشل حفظ الإعدادات" });
    }
  });

  app.post("/api/cookies", async (req, res) => {
    try {
      const { mode, sessionid, prToken, igSessionId, verify, cookies } = req.body as {
        mode?: string;
        sessionid?: string;
        prToken?: string;
        igSessionId?: string;
        verify?: boolean;
        cookies?: unknown;
      };
      fs.mkdirSync(STATE_DIR, { recursive: true });

      const cleanToken = (val: string | undefined, prefix: string): string => {
        let s = String(val || "").trim();
        if (s.startsWith(prefix)) s = s.slice(prefix.length).trim();
        return s;
      };

      if (mode === "tokens") {
        const cleanPr = cleanToken(prToken, "token=");
        const cleanIg = cleanToken(igSessionId, "sessionid=");
        if (!cleanPr && !cleanIg) {
          res.status(400).json({ error: "أدخل توكن PR.SOCIAL أو توكن إنستجرام على الأقل" });
          return;
        }
        let existing: Array<Record<string, unknown>> = [];
        if (fs.existsSync(COOKIES_PATH)) {
          try {
            const parsed = JSON.parse(fs.readFileSync(COOKIES_PATH, "utf8"));
            if (Array.isArray(parsed)) existing = parsed;
          } catch {
            existing = [];
          }
        }
        if (cleanPr) {
          existing = existing.filter(
            (c) => !(c.name === "token" && String(c.domain || "").includes("pr.social"))
          );
          existing.push({
            name: "token",
            value: cleanPr,
            domain: ".pr.social",
            path: "/",
            httpOnly: false,
            secure: true,
            sameSite: "Lax",
          });
        }
        if (cleanIg) {
          existing = existing.filter(
            (c) => !(c.name === "sessionid" && String(c.domain || "").includes("instagram"))
          );
          const igEntry = {
            name: "sessionid",
            value: cleanIg,
            domain: ".instagram.com",
            path: "/",
            httpOnly: true,
            secure: true,
            sameSite: "Lax",
          };
          existing.push(igEntry);
          fs.writeFileSync(SESSIONID_PATH, JSON.stringify([igEntry], null, 2), { mode: 0o600 });
        }
        fs.writeFileSync(COOKIES_PATH, JSON.stringify(existing, null, 2), { mode: 0o600 });
        appendLogLine(`dashboard: saved tokens (pr=${Boolean(cleanPr)}, ig=${Boolean(cleanIg)}) to state/cookies.json`);

        let verifyOutput = "";
        let verifiedOk = true;
        if (verify && !supervisor.child) {
          if (remoteLogin.child) {
            await stopRemoteLogin(true);
          }
          await reapOrphanBrowsers();
          const cliArgs = ["-m", "prbot.cli", "--config", CONFIG_PATH, "set-tokens"];
          if (cleanPr) cliArgs.push("--pr", cleanPr);
          if (cleanIg) cliArgs.push("--ig", cleanIg);
          const check = await new Promise<{ status: number | null; output: string }>((resolve) => {
            const proc = spawn("python3", cliArgs, {
              cwd: BOT_DIR,
              detached: true,
              env: {
                ...process.env,
                PYTHONPATH: BOT_SRC,
                PYTHONUNBUFFERED: "1",
                PYTHONOPTIMIZE: "1",
                NODE_OPTIONS: "--max-old-space-size=40",
              },
              stdio: ["ignore", "pipe", "pipe"],
            });
            let out = "";
            const timer = setTimeout(() => {
              killProcessTree(proc, "SIGKILL");
              out += "\n[timeout after 90s]";
            }, 90_000);
            proc.stdout?.on("data", (d) => {
              out += d.toString("utf8");
            });
            proc.stderr?.on("data", (d) => {
              out += d.toString("utf8");
            });
            proc.on("close", (code) => {
              clearTimeout(timer);
              killProcessTree(proc, "SIGKILL");
              resolve({ status: code, output: out.trim() });
            });
          });
          await reapOrphanBrowsers();
          verifiedOk = check.status === 0;
          verifyOutput = check.output;
          appendLogLine(`dashboard: token verification result ok=${verifiedOk}`);
        }

        res.json({
          ok: verifiedOk,
          verified: Boolean(verify),
          verifyOutput,
          cookies: readCookiesSummary(),
        });
        return;
      }

      if (mode === "sessionid") {
        if (!updateInstagramSessionId(sessionid || "")) {
          res.status(400).json({ error: "أدخل قيمة sessionid أولاً" });
          return;
        }
        appendLogLine(`dashboard: updated instagram sessionid in state/cookies.json`);
        res.json({ ok: true, cookies: readCookiesSummary() });
        return;
      }

      const rawList = typeof cookies === "string" ? JSON.parse(cookies) : cookies;
      const list = Array.isArray(rawList) ? rawList : (rawList as Record<string, unknown>)?.cookies;
      if (!Array.isArray(list) || list.length === 0) {
        res.status(400).json({ error: "ملف الكوكيز يجب أن يكون مصفوفة JSON غير فارغة" });
        return;
      }
      fs.writeFileSync(COOKIES_PATH, JSON.stringify(list, null, 2), { mode: 0o600 });
      const igEntry = list.find((c: Record<string, unknown>) => c?.name === "sessionid" && c?.value);
      if (igEntry) {
        fs.writeFileSync(SESSIONID_PATH, JSON.stringify([igEntry], null, 2), { mode: 0o600 });
      }
      appendLogLine(`dashboard: imported ${list.length} cookies into state/cookies.json`);
      res.json({ ok: true, cookies: readCookiesSummary() });
    } catch (err) {
      res.status(400).json({ error: err instanceof Error ? err.message : "فشل قراءة الكوكيز" });
    }
  });

  app.get("/api/session-vault/export", (_req, res) => {
    try {
      let list: Array<Record<string, unknown>> = [];
      if (fs.existsSync(COOKIES_PATH)) {
        const raw = JSON.parse(fs.readFileSync(COOKIES_PATH, "utf8"));
        list = Array.isArray(raw) ? raw : Array.isArray(raw?.cookies) ? raw.cookies : [];
      } else if (fs.existsSync(SESSIONID_PATH)) {
        const raw = JSON.parse(fs.readFileSync(SESSIONID_PATH, "utf8"));
        if (Array.isArray(raw)) list = raw;
      }
      res.json({
        ok: true,
        cookies: list,
        summary: readCookiesSummary(),
      });
    } catch (err) {
      res.status(500).json({ error: err instanceof Error ? err.message : "تعذر قراءة الجلسة" });
    }
  });

  app.get("/api/remote-login/status", (_req, res) => {
    res.json({
      ok: true,
      active: Boolean(remoteLogin.child),
      snapshot: remoteLogin.snapshot,
      lastError: remoteLogin.lastError,
      cookies: readCookiesSummary(),
    });
  });

  app.post("/api/remote-login/start", async (req, res) => {
    try {
      const target = String((req.body as { target?: string })?.target || "prsocial");
      const wasRunning = Boolean(supervisor.child || supervisor.desiredRunning);
      if (wasRunning) {
        await waitForSupervisorExit(5500);
      }
      const firstFrame = await startRemoteLogin(target);
      res.json({
        ok: true,
        active: Boolean(remoteLogin.child),
        pausedBot: wasRunning,
        snapshot: remoteLogin.snapshot,
        frame: firstFrame,
        cookies: readCookiesSummary(),
      });
    } catch (err) {
      await stopRemoteLogin(false).catch(() => {});
      res.status(500).json({
        error: err instanceof Error ? err.message : "تعذر فتح المتصفح الحي",
      });
    }
  });

  app.post("/api/remote-login/action", async (req, res) => {
    try {
      if (!remoteLogin.child) {
        res.status(409).json({ error: "جلسة المتصفح الحي غير مفتوحة حالياً" });
        return;
      }
      const body = (req.body || {}) as Record<string, unknown>;
      const cmd = String(body.cmd || "").trim();
      const restartBot = Boolean(body.restartBot);

      let payload: Record<string, unknown> = { cmd };
      if (cmd === "goto") {
        const target = String(body.target || "prsocial");
        if (!["prsocial", "prsocial_login", "instagram", "instagram_login"].includes(target)) {
          res.status(400).json({ error: "وجهة غير صالحة" });
          return;
        }
        payload = { cmd: "goto", target };
      } else if (cmd === "click") {
        const x = Number(body.x);
        const y = Number(body.y);
        if (!Number.isFinite(x) || !Number.isFinite(y)) {
          res.status(400).json({ error: "إحداثيات نقر غير صالحة" });
          return;
        }
        const maxW = Math.max(799, Number(remoteLogin.snapshot?.width || 800) - 1);
        const maxH = Math.max(559, Number(remoteLogin.snapshot?.height || 560) - 1);
        payload = { cmd: "click", x: Math.max(0, Math.min(maxW, x)), y: Math.max(0, Math.min(maxH, y)) };
      } else if (cmd === "type") {
        const text = String(body.text || "");
        if (!text || text.length > 500) {
          res.status(400).json({ error: "النص يجب أن يكون بين 1 و 500 حرف" });
          return;
        }
        payload = { cmd: "type", text };
      } else if (cmd === "key") {
        const key = String(body.key || "");
        if (!["Enter", "Backspace", "Tab", "Escape", "ArrowDown", "ArrowUp", "Delete"].includes(key)) {
          res.status(400).json({ error: "مفتاح غير مدعوم" });
          return;
        }
        payload = { cmd: "key", key };
      } else if (cmd === "scroll") {
        const dy = Number(body.dy ?? 300);
        payload = { cmd: "scroll", dy: Math.max(-1200, Math.min(1200, Number.isFinite(dy) ? dy : 300)) };
      } else if (cmd === "fill_credentials") {
        const username = String(body.username || "").slice(0, 200);
        const password = String(body.password || "").slice(0, 200);
        if (!username && !password) {
          res.status(400).json({ error: "أدخل البريد/اسم المستخدم أو كلمة المرور أولاً" });
          return;
        }
        payload = { cmd: "fill_credentials", username, password, autoLogin: Boolean(body.autoLogin) };
      } else if (cmd === "solve_robot") {
        payload = { cmd: "solve_robot", submit: Boolean(body.submit) };
      } else if (cmd === "screenshot" || cmd === "save_and_close" || cmd === "close") {
        if (cmd === "screenshot" && remoteLogin.waiter !== null && remoteLogin.snapshot) {
          res.json({
            ok: true,
            active: Boolean(remoteLogin.child),
            snapshot: remoteLogin.snapshot,
            cookies: readCookiesSummary(),
          });
          return;
        }
        payload = { cmd };
      } else {
        res.status(400).json({ error: "أمر متصفح غير معروف" });
        return;
      }

      const cmdTimeout =
        cmd === "solve_robot" || (cmd === "fill_credentials" && Boolean(body.autoLogin))
          ? 45_000
          : cmd === "goto"
            ? 30_000
            : 20_000;
      const result = await sendRemoteCommand(payload, cmdTimeout);
      if (cmd === "save_and_close" || cmd === "close") {
        await stopRemoteLogin(false);
        const cookiesSummary = readCookiesSummary();
        if (cmd === "save_and_close" && restartBot) {
          const cfg = getConfigData();
          if (validateConfig(cfg).length === 0) {
            startSupervisor(false);
          }
        }
        res.json({
          ok: true,
          active: false,
          closed: true,
          saved: Number(result.saved || 0),
          cookies: cookiesSummary,
          supervisor: getSupervisorState(),
        });
        return;
      }

      res.json({
        ok: true,
        active: Boolean(remoteLogin.child),
        snapshot: remoteLogin.snapshot,
        cookies: readCookiesSummary(),
      });
    } catch (err) {
      res.status(500).json({
        error: err instanceof Error ? err.message : "فشل تنفيذ الأمر في المتصفح الحي",
      });
    }
  });

  app.post("/api/2fa", (req, res) => {
    const code = String((req.body as { code?: string })?.code || "").trim();
    if (!code) {
      res.status(400).json({ error: "أدخل رمز التحقق أولاً" });
      return;
    }
    fs.mkdirSync(STATE_DIR, { recursive: true });
    fs.writeFileSync(CODE_PATH, code, "utf8");
    appendLogLine(`dashboard: wrote 2FA code to state/code.txt`);
    res.json({ ok: true });
  });

  app.post("/api/supervisor/start", async (req, res) => {
    const dryRun = Boolean((req.body as { dryRun?: boolean })?.dryRun);
    const cfg = getConfigData();
    const problems = validateConfig(cfg);
    if (!dryRun && problems.length > 0) {
      res.status(400).json({
        error: "يرجى استكمال بيانات الدخول أو تسجيل الدخول المباشر أولاً قبل التشغيل الفعلي",
        problems,
      });
      return;
    }
    if (remoteLogin.child) {
      await stopRemoteLogin(true);
    }
    startSupervisor(dryRun);
    res.json({ ok: true, supervisor: getSupervisorState() });
  });

  app.post("/api/supervisor/stop", (_req, res) => {
    stopSupervisor();
    res.json({ ok: true, supervisor: getSupervisorState() });
  });

  app.post("/api/action", async (req, res) => {
    const cmd = String((req.body as { cmd?: string })?.cmd || "");
    const allowed = new Set(["doctor", "status", "account", "tasks", "resume", "reconcile", "login", "export-cookies", "import-cookies"]);
    if (!allowed.has(cmd)) {
      res.status(400).json({ error: "أمر غير مدعوم" });
      return;
    }
    const usesBrowser = new Set(["tasks", "resume", "reconcile", "login", "export-cookies", "import-cookies"]).has(cmd);
    if (usesBrowser) {
      if (supervisor.child) {
        res.status(409).json({ error: "أوقف التشغيل المستمر أولاً قبل تشغيل أمر متصفح لتجنب استهلاك الذاكرة" });
        return;
      }
      if (remoteLogin.child) {
        await stopRemoteLogin(true);
      }
      await reapOrphanBrowsers();
    }
    ensureDirsAndConfig();
    if (cmd === "doctor") {
      cachedEnvCheck = null;
    }
    const args = ["-m", "prbot.cli", "--config", CONFIG_PATH, cmd];
    if (cmd === "import-cookies") args.push("--force");
    if (cmd === "tasks") args.push("--limit", "30");

    const proc = spawn("python3", args, {
      cwd: BOT_DIR,
      detached: true,
      env: {
        ...process.env,
        PYTHONPATH: BOT_SRC,
        PYTHONUNBUFFERED: "1",
        PYTHONOPTIMIZE: "1",
        NODE_OPTIONS: "--max-old-space-size=40",
      },
    });
    let output = "";
    const timer = setTimeout(() => {
      killProcessTree(proc, "SIGKILL");
      output += "\n[timeout after 90s]";
    }, 90_000);

    proc.stdout.on("data", (d) => {
      output += d.toString("utf8");
    });
    proc.stderr.on("data", (d) => {
      output += d.toString("utf8");
    });
    proc.on("close", (code) => {
      clearTimeout(timer);
      killProcessTree(proc, "SIGKILL");
      res.json({ ok: code === 0, exitCode: code, output: output.trim() });
    });
  });

  app.post("/api/tests/run", async (req, res) => {
    const testName = String((req.body as { test?: string })?.test || "test_e2e");
    const allowedTests = new Set(["test_e2e", "test_resume", "test_review", "test_blocked", "test_limit"]);
    if (!allowedTests.has(testName)) {
      res.status(400).json({ error: "اختبار غير معروف" });
      return;
    }
    if (remoteLogin.child) {
      await stopRemoteLogin(true);
    }
    const started = Date.now();
    const testFile = path.join(BOT_DIR, "tests", `${testName}.py`);
    const proc = spawn("python3", [testFile], {
      cwd: BOT_DIR,
      detached: true,
      env: {
        ...process.env,
        PYTHONUNBUFFERED: "1",
        PYTHONOPTIMIZE: "1",
        NODE_OPTIONS: "--max-old-space-size=40",
      },
    });
    let output = "";
    const timer = setTimeout(() => {
      killProcessTree(proc, "SIGKILL");
      output += "\n[timeout]";
    }, 240_000);

    proc.stdout.on("data", (d) => {
      output += d.toString("utf8");
    });
    proc.stderr.on("data", (d) => {
      output += d.toString("utf8");
    });
    proc.on("close", (code) => {
      clearTimeout(timer);
      killProcessTree(proc, "SIGKILL");
      res.json({
        ok: code === 0,
        exitCode: code,
        durationMs: Date.now() - started,
        output: output.trim(),
      });
    });
  });

  if (process.env.NODE_ENV !== "production") {
    const viteReady = import("vite").then(({ createServer: createViteServer }) =>
      createViteServer({
        server: { middlewareMode: true },
        appType: "spa",
      }).then((v) => v.middlewares)
    );
    app.use((req, res, next) => {
      viteReady
        .then((middlewares) => middlewares(req, res, next))
        .catch(next);
    });
  } else {
    const distDir = path.resolve(__dirname, "dist");
    app.use(express.static(distDir));
    app.get("*", (_req, res) => {
      res.sendFile(path.join(distDir, "index.html"));
    });
  }

  const httpServer = app.listen(PORT, "0.0.0.0", () => {
    console.log(`PR.SOCIAL Bot Console listening on http://0.0.0.0:${PORT}`);
    if (shouldAutoStart) {
      setTimeout(() => {
        const cfg = getConfigData();
        if (validateConfig(cfg).length === 0) {
          startSupervisor(savedMeta.dryRun);
          void notifyTelegramStartup();
        } else {
          supervisor.desiredRunning = false;
          saveSupervisorMeta();
        }
      }, 1500);
    }
  });

  const gracefulShutdown = (sig: NodeJS.Signals) => {
    appendLogLine(`server: received ${sig}, stopping child browsers cleanly`);
    clearRemoteIdleTimer();
    if (supervisor.restartTimer) {
      clearTimeout(supervisor.restartTimer);
      supervisor.restartTimer = null;
    }
    killProcessTree(remoteLogin.child, "SIGKILL");
    killProcessTree(supervisor.child, "SIGKILL");
    httpServer.close(() => {
      process.exit(0);
    });
    setTimeout(() => process.exit(0), 1500).unref();
  };

  process.on("SIGTERM", () => gracefulShutdown("SIGTERM"));
  process.on("SIGINT", () => gracefulShutdown("SIGINT"));
}

startServer().catch((err) => {
  console.error("Server failed to start:", err);
  process.exit(1);
});
