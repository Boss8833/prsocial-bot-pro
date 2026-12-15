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

    def close(self) -> None:
        self.conn.close()
