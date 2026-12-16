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
import type { LedgerRow, LedgerStats, OverviewResponse, SequenceAnalysisReport } from "../types";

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
