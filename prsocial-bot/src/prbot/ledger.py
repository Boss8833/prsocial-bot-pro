"""SQLite ledger: one row per task attempt with reward and status."""
from __future__ import annotations

import os
import sqlite3
from typing import Any, Optional

from .util import utcnow_iso

SCHEMA = """
CREATE TABLE IF NOT EXISTS tasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL,
    network TEXT,
    action TEXT,
    target TEXT,
    account TEXT,
    reward REAL DEFAULT 0,
    status TEXT,
    detail TEXT,
    duration_sec REAL,
    raw TEXT
);
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT
);
CREATE TABLE IF NOT EXISTS target_memory (
    target TEXT PRIMARY KEY,
    fails INTEGER DEFAULT 0,
    last_reason TEXT,
    cooldown_until REAL DEFAULT 0,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS learned_selectors (
    pattern_key TEXT PRIMARY KEY,
    target_site TEXT NOT NULL,
    goal TEXT NOT NULL,
    action TEXT NOT NULL,
    selector TEXT NOT NULL,
    text_hint TEXT DEFAULT '',
    hits INTEGER DEFAULT 1,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_tasks_status ON tasks(status);
"""


class Ledger:
    def __init__(self, path: str):
        self.path = path
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        self.conn = sqlite3.connect(path)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    def record(
        self,
        status: str,
        network: str = "",
        action: str = "",
        target: str = "",
        account: str = "",
        reward: float = 0.0,
        detail: str = "",
        duration_sec: float = 0.0,
        raw: Optional[dict] = None,
    ) -> int:
        import json

        cur = self.conn.execute(
            "INSERT INTO tasks (created_at, network, action, target, account, reward, status, detail, duration_sec, raw)"
            " VALUES (?,?,?,?,?,?,?,?,?,?)",
            (
                utcnow_iso(),
                network,
                action,
                target,
                account,
                float(reward or 0),
                status,
                detail[:2000],
                float(duration_sec or 0),
                json.dumps(raw, ensure_ascii=False) if raw else None,
            ),
        )
        self.conn.commit()
        return int(cur.lastrowid)

    def update(self, task_id: int, **fields: Any) -> None:
        if not fields:
            return
        sets = ", ".join("%s=?" % k for k in fields)
        self.conn.execute(
            "UPDATE tasks SET %s WHERE id=?" % sets, (*fields.values(), task_id)
        )
        self.conn.commit()

    def stats(self) -> dict[str, Any]:
        """Count the rows per status.

        Only a completed task counts as earned money: a task the platform
        still reviews ("reviewing") is submitted but not paid yet.
        """
        row = self.conn.execute(
            "SELECT COUNT(*) total,"
            " SUM(CASE WHEN status='completed' THEN 1 ELSE 0 END) completed,"
            " SUM(CASE WHEN status='failed' THEN 1 ELSE 0 END) failed,"
            " SUM(CASE WHEN status='reviewing' THEN 1 ELSE 0 END) reviewing,"
            " SUM(CASE WHEN status='rejected' THEN 1 ELSE 0 END) rejected,"
            " SUM(CASE WHEN status='skipped' THEN 1 ELSE 0 END) skipped,"
            " SUM(CASE WHEN status='completed' THEN reward ELSE 0 END) earned,"
            " SUM(CASE WHEN status='reviewing' THEN reward ELSE 0 END) pending"
            " FROM tasks"
        ).fetchone()
        return {
            "total": row["total"] or 0,
            "completed": row["completed"] or 0,
            "failed": row["failed"] or 0,
            "reviewing": row["reviewing"] or 0,
            "rejected": row["rejected"] or 0,
            "skipped": row["skipped"] or 0,
            "earned": round(float(row["earned"] or 0.0), 6),
            "pending": round(float(row["pending"] or 0.0), 6),
        }

    def rows_by_status(self, status: str) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT * FROM tasks WHERE status=? ORDER BY id ASC", (status,)
        ).fetchall()
        return [dict(r) for r in rows]

    def recent(self, limit: int = 20) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT * FROM tasks ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
        return [dict(r) for r in rows]

    def set_meta(self, key: str, value: str) -> None:
        self.conn.execute(
            "INSERT INTO meta (key, value) VALUES (?,?)"
            " ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, value),
        )
        self.conn.commit()

    def get_meta(self, key: str, default: str = "") -> str:
        row = self.conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return row["value"] if row else default

    def remember_failure(self, target: str, reason: str, hard: bool = False, cooldown_sec: int = 7200) -> int:
        import time

        key = (target or "").strip().lower().lstrip("@")
        if not key:
            return 0
        row = self.conn.execute(
            "SELECT fails FROM target_memory WHERE target=?", (key,)
        ).fetchone()
        fails = int(row["fails"]) + (2 if hard else 1) if row else (2 if hard else 1)
        mult = min(12, max(1, fails))
        until = time.time() + (86400 * 7 if hard else cooldown_sec * mult)
        self.conn.execute(
            "INSERT INTO target_memory (target, fails, last_reason, cooldown_until, updated_at)"
            " VALUES (?,?,?,?,?)"
            " ON CONFLICT(target) DO UPDATE SET"
            " fails=excluded.fails, last_reason=excluded.last_reason,"
            " cooldown_until=excluded.cooldown_until, updated_at=excluded.updated_at",
            (key, fails, (reason or "")[:300], until, utcnow_iso()),
        )
        self.conn.commit()
        return fails

    def remember_success(self, target: str) -> None:
        key = (target or "").strip().lower().lstrip("@")
        if not key:
            return
        self.conn.execute("DELETE FROM target_memory WHERE target=?", (key,))
        self.conn.commit()

    def suppressed_targets(self) -> set[str]:
        import time

        now = time.time()
        rows = self.conn.execute(
            "SELECT target FROM target_memory WHERE fails >= 2 OR cooldown_until > ?",
            (now,),
        ).fetchall()
        return {str(r["target"]).lower() for r in rows if r["target"]}

    def remember_selector(
        self,
        pattern_key: str,
        target_site: str,
        goal: str,
        action: str,
        selector: str,
        text_hint: str = "",
    ) -> None:
        if not pattern_key or not selector:
            return
        self.conn.execute(
            "INSERT INTO learned_selectors (pattern_key, target_site, goal, action, selector, text_hint, hits, updated_at)"
            " VALUES (?,?,?,?,?,?,1,?)"
            " ON CONFLICT(pattern_key) DO UPDATE SET"
            " selector=excluded.selector, text_hint=excluded.text_hint,"
            " hits=learned_selectors.hits + 1, updated_at=excluded.updated_at",
            (
                pattern_key[:160],
                target_site[:32],
                goal[:64],
                action[:32],
                selector[:240],
                text_hint[:120],
                utcnow_iso(),
            ),
        )
        self.conn.commit()

    def lookup_selectors(self, target_site: str, goal: str, limit: int = 4) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT pattern_key, action, selector, text_hint, hits FROM learned_selectors"
            " WHERE target_site=? AND goal=? ORDER BY hits DESC, updated_at DESC LIMIT ?",
            (target_site[:32], goal[:64], int(limit)),
        ).fetchall()
        return [dict(r) for r in rows]

    def forget_selector(self, pattern_key: str) -> None:
        if not pattern_key:
            return
        self.conn.execute("DELETE FROM learned_selectors WHERE pattern_key=?", (pattern_key[:160],))
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()
