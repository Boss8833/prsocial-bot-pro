"""Test the review state of the platform.

After the worker confirms the action the platform moves the task to
"قيد المراجعة" and pays it later.  The bot must

  * record that as a submitted task, not as a failure,
  * keep working instead of stopping with "too many consecutive errors",
  * turn the row into a paid one as soon as the platform shows the money.

Run:  python3 tests/test_review.py
"""
from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "src"))

from fixture_server import STATE, free_port, serve  # noqa: E402


def rows_of(ledger: str):
    conn = sqlite3.connect(ledger)
    rows = conn.execute("SELECT status, target, reward FROM tasks ORDER BY id").fetchall()
    conn.close()
    return rows


def main() -> int:
    port = free_port()
    srv = serve(port)
    base = "http://127.0.0.1:%d" % port
    tmp = tempfile.mkdtemp(prefix="prbot-review-")
    cfg = {
        "state_dir": os.path.join(tmp, "state"),
        "browser": {"headless": True, "viewport": {"width": 1280, "height": 900}},
        "prsocial": {"base_url": base, "username": "demo@pr.social", "password": "secret",
                     "tasks_path": "/tasks"},
        "instagram": {"base_url": base, "username": "demo_ig", "password": "secret"},
        "runner": {"delay_min_sec": 0.2, "delay_max_sec": 0.5, "verify_timeout_sec": 30,
                   "verify_poll_sec": 2, "action_timeout_sec": 20,
                   "review_grace_sec": 4, "max_consecutive_errors": 2},
    }
    cfg_path = os.path.join(tmp, "config.json")
    with open(cfg_path, "w", encoding="utf-8") as fh:
        json.dump(cfg, fh, indent=2)

    # the platform keeps every task under review and never pays it
    STATE["review_forever"] = True

    env = dict(os.environ)
    env["PYTHONPATH"] = os.path.join(ROOT, "src")
    cmd = [sys.executable, "-m", "prbot.cli", "--config", cfg_path, "--log-level", "INFO",
           "run", "--max-tasks", "3"]
    print("running:", " ".join(cmd))
    proc = subprocess.run(cmd, cwd=ROOT, env=env, capture_output=True, text=True, timeout=600)
    print(proc.stdout[-6000:])
    if proc.returncode != 0:
        print("STDERR:", proc.stderr[-3000:])

    ok = True

    def check(name, condition, detail=""):
        nonlocal ok
        print(("OK   " if condition else "FAIL ") + name + ("" if condition else " " + str(detail)))
        if not condition:
            ok = False

    check("the run ended without an error", proc.returncode == 0, proc.returncode)
    check("the run did not stop on consecutive errors",
          "too many consecutive errors" not in proc.stdout, proc.stdout[-300:])
    check("every task was confirmed", STATE["checks"] == 3, STATE["checks"])

    ledger = os.path.join(tmp, "state", "ledger.sqlite3")
    rows = rows_of(ledger)
    print("ledger rows:", rows)
    reviewing = [r for r in rows if r[0] == "reviewing"]
    failed = [r for r in rows if r[0] == "failed"]
    check("three tasks are under review", len(reviewing) == 3, rows)
    check("no task is counted as failed", not failed, rows)
    check("the expected reward is kept", all((r[2] or 0) > 0 for r in reviewing), reviewing)

    # the platform pays the tasks now
    STATE["paid"].update(STATE["review"])
    cmd2 = [sys.executable, "-m", "prbot.cli", "--config", cfg_path, "--log-level", "INFO",
            "reconcile"]
    proc2 = subprocess.run(cmd2, cwd=ROOT, env=env, capture_output=True, text=True, timeout=300)
    print(proc2.stdout[-3000:])
    rows = rows_of(ledger)
    print("ledger rows after the payment:", rows)
    completed = [r for r in rows if r[0] == "completed"]
    check("the reviewed tasks are paid now", len(completed) == 3, rows)
    check("the rewards are counted", sum((r[2] or 0) for r in completed) > 0.009, completed)

    srv.shutdown()
    print("RESULT:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
