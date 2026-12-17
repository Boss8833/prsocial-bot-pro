import {
  collection,
  doc,
  getDoc,
  getDocs,
  limit,
  query,
  serverTimestamp,
  setDoc,
  where,
} from "firebase/firestore";
import { db, handleFirestoreError, OperationType } from "../firebase";
import type {
  LedgerRow,
  LedgerStats,
  OverviewResponse,
  SequenceAnalysisReport,
  SessionVaultMeta,
} from "../types";

const TASK_STATUSES = new Set([
  "completed",
  "reviewing",
  "failed",
  "rejected",
  "skipped",
  "lost",
  "duplicate",
]);

const VALID_COMMANDS = new Set([
  "none",
  "resume",
  "reconcile",
  "doctor",
  "restart",
  "update_sessionid",
]);

function clampStr(val: unknown, max: number): string {
  return String(val ?? "").trim().slice(0, max);
}

function nonNegNum(val: unknown): number {
  const n = Number(val ?? 0);
  return Number.isFinite(n) && n >= 0 ? n : 0;
}

const syncedFingerprints = new Map<string, string>();
let lastSummarySyncAt = 0;

function toBase64(bytes: Uint8Array): string {
  let bin = "";
  for (let i = 0; i < bytes.length; i += 1) {
    bin += String.fromCharCode(bytes[i]);
  }
  return btoa(bin);
}

function fromBase64(b64: string): Uint8Array<ArrayBuffer> {
  const bin = atob(b64);
  const out = new Uint8Array(new ArrayBuffer(bin.length));
  for (let i = 0; i < bin.length; i += 1) {
    out[i] = bin.charCodeAt(i);
  }
  return out;
}

function filterSessionCookies(cookies: Array<Record<string, unknown>>): Array<Record<string, unknown>> {
  const relevantDomains = ["pr.social", "instagram.com", "facebook.com"];
  return cookies.filter((c) => {
    if (!c || typeof c !== "object" || !c.name || !c.value) return false;
    const dom = String(c.domain || "").toLowerCase();
    return relevantDomains.some((d) => dom.includes(d));
  });
}

async function deriveVaultKey(
  uid: string,
  salt: Uint8Array<ArrayBuffer>,
  passphrase?: string
): Promise<CryptoKey> {
  const enc = new TextEncoder();
  const material = enc.encode(`${uid}:${(passphrase || "").trim() || "prsocial-cloud-vault-v1"}`);
  const baseKey = await window.crypto.subtle.importKey("raw", material, "PBKDF2", false, ["deriveKey"]);
  return window.crypto.subtle.deriveKey(
    { name: "PBKDF2", salt, iterations: 120_000, hash: "SHA-256" },
    baseKey,
    { name: "AES-GCM", length: 256 },
    false,
    ["encrypt", "decrypt"]
  );
}

export function vaultFingerprint(cookies: Array<Record<string, unknown>>): string {
  const filtered = filterSessionCookies(cookies);
  return filtered
    .map((c) => `${String(c.domain || "")}|${String(c.name || "")}=${String(c.value || "")}`)
    .sort()
    .join(";");
}

export async function saveSessionVaultToCloud(
  uid: string,
  rawCookies: Array<Record<string, unknown>>,
  passphrase?: string,
  force = false
): Promise<{ saved: boolean; meta: SessionVaultMeta }> {
  const filtered = filterSessionCookies(rawCookies);
  const hasPrSocial = filtered.some((c) => String(c.domain || "").includes("pr.social") && Boolean(c.value));
  const hasInstagramSession = filtered.some(
    (c) => String(c.name || "") === "sessionid" && String(c.domain || "").includes("instagram") && Boolean(c.value)
  );
  const fp = vaultFingerprint(filtered);
  if (!force && (!fp || syncedFingerprints.get(`vault:${uid}`) === fp)) {
    return {
      saved: false,
      meta: {
        exists: Boolean(fp),
        cookieCount: filtered.length,
        hasPrSocial,
        hasInstagramSession,
        updatedAt: null,
      },
    };
  }

  const salt = window.crypto.getRandomValues(new Uint8Array(16));
  const iv = window.crypto.getRandomValues(new Uint8Array(12));
  const key = await deriveVaultKey(uid, salt, passphrase);
  const plainBytes = new TextEncoder().encode(JSON.stringify(filtered));
  const cipherBuf = await window.crypto.subtle.encrypt({ name: "AES-GCM", iv }, key, plainBytes);
  const ciphertext = toBase64(new Uint8Array(cipherBuf));
  if (ciphertext.length > 65_000) {
    throw new Error("حجم بيانات الجلسة يتجاوز الحد المسموح للحفظ السحابي");
  }

  const vaultPath = `users/${uid}/session_vault/primary`;
  try {
    await setDoc(doc(db, "users", uid, "session_vault", "primary"), {
      ownerId: uid,
      ciphertext: clampStr(ciphertext, 65_000),
      iv: clampStr(toBase64(iv), 64),
      salt: clampStr(toBase64(salt), 64),
      cookieCount: Math.min(500, filtered.length),
      hasPrSocial,
      hasInstagramSession,
      updatedAt: serverTimestamp(),
    });
    syncedFingerprints.set(`vault:${uid}`, fp);
    return {
      saved: true,
      meta: {
        exists: true,
        cookieCount: filtered.length,
        hasPrSocial,
        hasInstagramSession,
        updatedAt: new Date().toISOString(),
      },
    };
  } catch (err) {
    handleFirestoreError(err, OperationType.WRITE, vaultPath);
  }
}

export async function loadSessionVaultFromCloud(
  uid: string,
  passphrase?: string
): Promise<{
  meta: SessionVaultMeta;
  cookies: Array<Record<string, unknown>> | null;
  decryptError?: boolean;
}> {
  const vaultPath = `users/${uid}/session_vault/primary`;
  try {
    const snap = await getDoc(doc(db, "users", uid, "session_vault", "primary"));
    if (!snap.exists()) {
      return {
        meta: { exists: false, cookieCount: 0, hasPrSocial: false, hasInstagramSession: false, updatedAt: null },
        cookies: null,
      };
    }
    const d = snap.data();
    const updatedAt = d.updatedAt?.toDate ? d.updatedAt.toDate().toISOString() : null;
    const meta: SessionVaultMeta = {
      exists: true,
      cookieCount: nonNegNum(d.cookieCount),
      hasPrSocial: Boolean(d.hasPrSocial),
      hasInstagramSession: Boolean(d.hasInstagramSession),
      updatedAt,
    };
    try {
      const salt = fromBase64(String(d.salt || ""));
      const iv = fromBase64(String(d.iv || ""));
      const cipher = fromBase64(String(d.ciphertext || ""));
      const key = await deriveVaultKey(uid, salt, passphrase);
      const plainBuf = await window.crypto.subtle.decrypt({ name: "AES-GCM", iv }, key, cipher);
      const parsed = JSON.parse(new TextDecoder().decode(plainBuf));
      const cookies = Array.isArray(parsed) ? (parsed as Array<Record<string, unknown>>) : [];
      const fp = vaultFingerprint(cookies);
      if (fp) syncedFingerprints.set(`vault:${uid}`, fp);
      return { meta, cookies };
    } catch {
      return { meta, cookies: null, decryptError: true };
    }
  } catch (err) {
    handleFirestoreError(err, OperationType.GET, vaultPath);
  }
}

export async function loadCloudSnapshot(uid: string): Promise<{
  stats: LedgerStats | null;
  recent: LedgerRow[];
  analyses: SequenceAnalysisReport[];
}> {
  let stats: LedgerStats | null = null;
  const summaryPath = `users/${uid}/bot_state/summary`;
  try {
    const snap = await getDoc(doc(db, "users", uid, "bot_state", "summary"));
    if (snap.exists()) {
      const d = snap.data();
      stats = {
        total: nonNegNum(d.total),
        completed: nonNegNum(d.completed),
        reviewing: nonNegNum(d.reviewing),
        failed: nonNegNum(d.failed),
        rejected: nonNegNum(d.rejected),
        skipped: nonNegNum(d.skipped),
        earned: nonNegNum(d.earned),
        pending: nonNegNum(d.pending),
      };
    }
  } catch (err) {
    handleFirestoreError(err, OperationType.GET, summaryPath);
  }

  const tasksPath = `users/${uid}/task_records`;
  const recent: LedgerRow[] = [];
  try {
    const q = query(
      collection(db, "users", uid, "task_records"),
      where("ownerId", "==", uid),
      limit(30)
    );
    const snaps = await getDocs(q);
    for (const s of snaps.docs) {
      const d = s.data();
      recent.push({
        id: nonNegNum(d.localTaskId),
        created_at: clampStr(d.recordedAt, 64),
        network: clampStr(d.network, 40) || "instagram",
        action: clampStr(d.action, 40) || "follow+like",
        target: clampStr(d.target, 120),
        account: "",
        reward: nonNegNum(d.reward),
        status: clampStr(d.status, 32) || "completed",
        detail: clampStr(d.detail, 500),
        duration_sec: nonNegNum(d.durationSec),
      });
    }
    recent.sort((a, b) => b.id - a.id);
  } catch (err) {
    handleFirestoreError(err, OperationType.LIST, tasksPath);
  }

  const analysesPath = `users/${uid}/sequence_analyses`;
  const analyses: SequenceAnalysisReport[] = [];
  try {
    const q = query(
      collection(db, "users", uid, "sequence_analyses"),
      where("ownerId", "==", uid),
      limit(12)
    );
    const snaps = await getDocs(q);
    for (const s of snaps.docs) {
      const d = s.data();
      const ts = d.createdAt?.toDate ? d.createdAt.toDate().toISOString() : "";
      analyses.push({
        id: s.id,
        headline: clampStr(d.headline, 200),
        rootCause: clampStr(d.rootCause, 800),
        nextAction: clampStr(d.nextAction, 500),
        stepsOrder: clampStr(d.stepsOrder, 1000),
        recommendedCommand: clampStr(d.recommendedCommand, 40) as SequenceAnalysisReport["recommendedCommand"],
        engineState: clampStr(d.engineState, 64),
        createdAt: ts,
      });
    }
    analyses.sort((a, b) => (b.createdAt || "").localeCompare(a.createdAt || ""));
  } catch (err) {
    handleFirestoreError(err, OperationType.LIST, analysesPath);
  }

  return { stats, recent, analyses };
}

export async function syncOverviewToCloud(uid: string, overview: OverviewResponse): Promise<number> {
  const now = Date.now();
  const s = overview.ledger.stats;
  if (s.total === 0 && overview.ledger.recent.length === 0) {
    return 0;
  }

  const summaryPayload = {
    ownerId: uid,
    total: nonNegNum(s.total),
    completed: nonNegNum(s.completed),
    reviewing: nonNegNum(s.reviewing),
    failed: nonNegNum(s.failed),
    rejected: nonNegNum(s.rejected),
    skipped: nonNegNum(s.skipped),
    earned: nonNegNum(s.earned),
    pending: nonNegNum(s.pending),
    lastTask: clampStr(overview.status?.last_task, 120),
    engineState: clampStr(overview.status?.state || (overview.supervisor.running ? "running" : "idle"), 64),
    engineReason: clampStr(overview.status?.reason, 500),
  };

  const summaryFp = JSON.stringify(summaryPayload);
  let writes = 0;

  if (syncedFingerprints.get(`sum:${uid}`) !== summaryFp && now - lastSummarySyncAt >= 10_000) {
    lastSummarySyncAt = now;
    const summaryPath = `users/${uid}/bot_state/summary`;
    try {
      await setDoc(doc(db, "users", uid, "bot_state", "summary"), {
        ...summaryPayload,
        updatedAt: serverTimestamp(),
      });
      syncedFingerprints.set(`sum:${uid}`, summaryFp);
      writes += 1;
    } catch (err) {
      handleFirestoreError(err, OperationType.WRITE, summaryPath);
    }
  }

  for (const row of overview.ledger.recent.slice(0, 15)) {
    const taskKey = `task_${nonNegNum(row.id)}`;
    const safeStatus = TASK_STATUSES.has(row.status) ? row.status : "failed";
    const payload = {
      ownerId: uid,
      localTaskId: nonNegNum(row.id),
      network: clampStr(row.network || "instagram", 40) || "instagram",
      action: clampStr(row.action || "follow+like", 40) || "follow+like",
      target: clampStr(row.target, 120),
      reward: nonNegNum(row.reward),
      status: safeStatus,
      detail: clampStr(row.detail, 500),
      durationSec: nonNegNum(row.duration_sec),
      recordedAt: clampStr(row.created_at, 64),
    };
    const fp = JSON.stringify(payload);
    if (syncedFingerprints.get(`${uid}:${taskKey}`) === fp) {
      continue;
    }
    const taskPath = `users/${uid}/task_records/${taskKey}`;
    try {
      await setDoc(doc(db, "users", uid, "task_records", taskKey), {
        ...payload,
        updatedAt: serverTimestamp(),
      });
      syncedFingerprints.set(`${uid}:${taskKey}`, fp);
      writes += 1;
    } catch (err) {
      handleFirestoreError(err, OperationType.WRITE, taskPath);
    }
  }

  return writes;
}

export async function saveSequenceAnalysisToCloud(
  uid: string,
  report: Omit<SequenceAnalysisReport, "id" | "createdAt">
): Promise<string> {
  const analysisId = `seq_${Date.now()}`;
  const path = `users/${uid}/sequence_analyses/${analysisId}`;
  const cmd = VALID_COMMANDS.has(report.recommendedCommand) ? report.recommendedCommand : "none";
  try {
    await setDoc(doc(db, "users", uid, "sequence_analyses", analysisId), {
      ownerId: uid,
      headline: clampStr(report.headline || "تحليل تسلسل المهام", 200),
      rootCause: clampStr(report.rootCause, 800),
      nextAction: clampStr(report.nextAction, 500),
      stepsOrder: clampStr(report.stepsOrder, 1000),
      recommendedCommand: cmd,
      engineState: clampStr(report.engineState || "unknown", 64),
      createdAt: serverTimestamp(),
    });
    return analysisId;
  } catch (err) {
    handleFirestoreError(err, OperationType.CREATE, path);
  }
}
