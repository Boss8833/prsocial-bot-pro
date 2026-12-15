"""Test the resume path: a task that was started but never confirmed.

That is exactly the state the live account was in: the follow was done but
the "verify my follow" button was never pressed, so the task stayed in
"قيد التنفيذ" and blocked every other task.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "src"))

from fixture_server import STATE, free_port, serve  # noqa: E402


def main() -> int:
    port = free_port()
    srv = serve(port)
    base = "http://127.0.0.1:%d" % port
    tmp = tempfile.mkdtemp(prefix="prbot-resume-")
    cfg = {
        "state_dir": os.path.join(tmp, "state"),
        "browser": {"headless": True, "viewport": {"width": 1280, "height": 900}},
        "prsocial": {"base_url": base, "username": "demo@pr.social", "password": "secret",
                     "tasks_path": "/tasks"},
        "instagram": {"base_url": base, "username": "demo_ig", "password": "secret"},
        "runner": {"delay_min_sec": 0.2, "delay_max_sec": 0.5, "verify_timeout_sec": 60,
                   "verify_poll_sec": 2, "action_timeout_sec": 20},
    }
    cfg_path = os.path.join(tmp, "config.json")
    with open(cfg_path, "w", encoding="utf-8") as fh:
        json.dump(cfg, fh, indent=2)

    # a task that was started and never confirmed
    req = urllib.request.Request(base + "/api/mock/start/c0", method="POST", data=b"")
    urllib.request.urlopen(req, timeout=10).read()
    print("task c0 left in progress")

    env = dict(os.environ)
    env["PYTHONPATH"] = os.path.join(ROOT, "src")
    cmd = [sys.executable, "-m", "prbot.cli", "--config", cfg_path, "--log-level", "INFO", "resume"]
    proc = subprocess.run(cmd, cwd=ROOT, env=env, capture_output=True, text=True, timeout=600)
    print(proc.stdout[-5000:])
    if proc.returncode != 0:
        print("STDERR:", proc.stderr[-3000:])
    srv.shutdown()

    ok = True

    def check(name, condition, detail=""):
        nonlocal ok
        print(("OK   " if condition else "FAIL ") + name + (" " + str(detail) if not condition else ""))
        if not condition:
            ok = False

    check("the pending task was followed", "adarpoonawalla" in STATE["followed"], STATE["followed"])
    check("the pending task was liked", "POST0" in STATE["liked"], STATE["liked"])
    check("the confirm button was pressed", STATE["checks"] == 1, STATE["checks"])
    check("the task was paid", "c0" in STATE["paid"], STATE["paid"])

    ledger = os.path.join(tmp, "state", "ledger.sqlite3")
    if os.path.exists(ledger):
        import sqlite3

        conn = sqlite3.connect(ledger)
        rows = conn.execute("SELECT status, action, target, reward FROM tasks").fetchall()
        print("ledger rows:", rows)
        check("the resume is in the ledger", any(r[0] == "completed" for r in rows), rows)
        conn.close()
    else:
        check("ledger written", False, "missing")

    print("RESULT:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
