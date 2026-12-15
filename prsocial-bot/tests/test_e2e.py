"""End-to-end test: the bot drives the mock pr.social + Instagram and earns rewards.

The mock mirrors the real markup, so the bot has to do the same thing a
human does: start the task, act on Instagram, press "verify my follow" and
wait for the platform to pay.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "src"))

from fixture_server import STATE, free_port, serve  # noqa: E402


def main() -> int:
    port = free_port()
    srv = serve(port)
    base = "http://127.0.0.1:%d" % port
    tmp = tempfile.mkdtemp(prefix="prbot-test-")
    cfg = {
        "state_dir": os.path.join(tmp, "state"),
        "browser": {"headless": True, "viewport": {"width": 1280, "height": 900}},
        "prsocial": {"base_url": base, "username": "demo@pr.social", "password": "secret",
                     "tasks_path": "/tasks"},
        "instagram": {"base_url": base, "username": "demo_ig", "password": "secret"},
        "runner": {"delay_min_sec": 0.2, "delay_max_sec": 0.5, "verify_timeout_sec": 60,
                   "verify_poll_sec": 2, "action_timeout_sec": 20, "max_consecutive_errors": 2},
    }
    cfg_path = os.path.join(tmp, "config.json")
    with open(cfg_path, "w", encoding="utf-8") as fh:
        json.dump(cfg, fh, indent=2)

    env = dict(os.environ)
    env["PYTHONPATH"] = os.path.join(ROOT, "src")
    env["PRBOT_CHROMIUM"] = os.environ.get("PRBOT_CHROMIUM", "")
    cmd = [sys.executable, "-m", "prbot.cli", "--config", cfg_path, "--log-level", "INFO",
           "run", "--max-tasks", "3"]
    print("running:", " ".join(cmd))
    proc = subprocess.run(cmd, cwd=ROOT, env=env, capture_output=True, text=True, timeout=600)
    print(proc.stdout[-8000:])
    if proc.returncode != 0:
        print("STDERR:", proc.stderr[-4000:])
    srv.shutdown()

    ok = True

    def check(name, condition, detail=""):
        nonlocal ok
        if condition:
            print("OK   %s" % name)
        else:
            print("FAIL %s %s" % (name, detail))
            ok = False

    check("follow of the follow+like task", "adarpoonawalla" in STATE["followed"], STATE["followed"])
    check("follow of the follow-only task", "gauravilaak" in STATE["followed"], STATE["followed"])
    check("no follow for the like-only task", "heybernavage" not in STATE["followed"], STATE["followed"])
    check("like of the follow+like task", "POST0" in STATE["liked"], STATE["liked"])
    check("like of the like-only task", "POST2" in STATE["liked"], STATE["liked"])
    check("confirm button pressed for every task", STATE["checks"] == 3, STATE["checks"])

    ledger = os.path.join(tmp, "state", "ledger.sqlite3")
    if os.path.exists(ledger):
        import sqlite3

        conn = sqlite3.connect(ledger)
        rows = conn.execute("SELECT status, target, reward FROM tasks").fetchall()
        print("ledger rows:", rows)
        completed = [r for r in rows if r[0] == "completed"]
        check("three completed tasks", len(completed) == 3, rows)
        check("rewards recorded", sum(r[2] or 0 for r in completed) > 0.009, completed)
        conn.close()
    else:
        check("ledger written", False, "missing")

    print("followed:", STATE["followed"])
    print("liked:", STATE["liked"])
    print("checks:", STATE["checks"])
    print("RESULT:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
