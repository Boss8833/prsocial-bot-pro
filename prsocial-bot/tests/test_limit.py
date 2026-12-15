"""Test the hourly limit of the platform.

When the account reaches the tasks-per-hour limit the site shows a
countdown of minutes and no task is offered.  The bot has to wait that
time out and continue working instead of stopping.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "src"))

from fixture_server import STATE, free_port, serve  # noqa: E402


def main() -> int:
    port = free_port()
    srv = serve(port)
    base = "http://127.0.0.1:%d" % port
    tmp = tempfile.mkdtemp(prefix="prbot-limit-")
    cfg = {
        "state_dir": os.path.join(tmp, "state"),
        "browser": {"headless": True, "viewport": {"width": 1280, "height": 900}},
        "prsocial": {"base_url": base, "username": "demo@pr.social", "password": "secret",
                     "tasks_path": "/tasks"},
        "instagram": {"base_url": base, "username": "demo_ig", "password": "secret"},
        "runner": {"delay_min_sec": 0.2, "delay_max_sec": 0.5, "verify_timeout_sec": 60,
                   "verify_poll_sec": 2, "action_timeout_sec": 20,
                   "idle_poll_sec": 5, "idle_max_sec": 10},
    }
    cfg_path = os.path.join(tmp, "config.json")
    with open(cfg_path, "w", encoding="utf-8") as fh:
        json.dump(cfg, fh, indent=2)

    # the platform limit is on for the next 70 seconds
    req = urllib.request.Request(base + "/api/mock/limit/70", method="POST", data=b"")
    urllib.request.urlopen(req, timeout=10).read()
    print("hourly limit switched on for 70s")

    env = dict(os.environ)
    env["PYTHONPATH"] = os.path.join(ROOT, "src")
    started = time.time()
    cmd = [sys.executable, "-m", "prbot.cli", "--config", cfg_path, "--log-level", "INFO",
           "run", "--max-tasks", "1"]
    proc = subprocess.run(cmd, cwd=ROOT, env=env, capture_output=True, text=True, timeout=600)
    took = time.time() - started
    print(proc.stdout[-4000:])
    srv.shutdown()

    ok = True

    def check(name, condition, detail=""):
        nonlocal ok
        print(("OK   " if condition else "FAIL ") + name + ("" if condition else " " + str(detail)))
        if not condition:
            ok = False

    check("the bot waited for the limit", took > 60, "%.1fs" % took)
    check("the bot kept working after the limit", "limit reached" in proc.stdout,
          proc.stdout[-400:])

    ledger = os.path.join(tmp, "state", "ledger.sqlite3")
    if os.path.exists(ledger):
        import sqlite3

        conn = sqlite3.connect(ledger)
        rows = conn.execute("SELECT status, target, reward FROM tasks").fetchall()
        print("ledger rows:", rows)
        check("a task was completed after the limit", any(r[0] == "completed" for r in rows), rows)
        conn.close()
    else:
        check("ledger written", False, "missing")

    print("RESULT:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
