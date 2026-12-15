"""The bot must not die when it cannot work.

When instagram is unreachable the bot has to keep running, write down what
it found (the analysis) and keep trying - that is the layer that replaced
the blind waiting.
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

from fixture_server import free_port, serve  # noqa: E402


def main() -> int:
    port = free_port()
    srv = serve(port)
    base = "http://127.0.0.1:%d" % port
    tmp = tempfile.mkdtemp(prefix="prbot-blocked-")
    cfg = {
        "state_dir": os.path.join(tmp, "state"),
        "browser": {"headless": True, "viewport": {"width": 1280, "height": 900}},
        "prsocial": {"base_url": base, "username": "demo@pr.social",
                     "password": "secret", "tasks_path": "/tasks"},
        # instagram points to nothing: no session and no way to log in
        "instagram": {"base_url": "http://127.0.0.1:8199", "username": "", "password": ""},
        "runner": {"delay_min_sec": 0.2, "delay_max_sec": 0.5,
                   "verify_timeout_sec": 20, "verify_poll_sec": 2,
                   "action_timeout_sec": 10, "idle_poll_sec": 5, "idle_max_sec": 10,
                   "ig_retry_sec": 5, "max_open_tasks": 0},
    }
    cfg_path = os.path.join(tmp, "config.json")
    with open(cfg_path, "w", encoding="utf-8") as fh:
        json.dump(cfg, fh, indent=2)

    env = dict(os.environ)
    env["PYTHONPATH"] = os.path.join(ROOT, "src")
    cmd = [sys.executable, "-m", "prbot.cli", "--config", cfg_path, "--log-level", "INFO",
           "run", "--max-duration-min", "1"]
    proc = subprocess.run(cmd, cwd=ROOT, env=env, capture_output=True, text=True, timeout=300)
    srv.shutdown()

    ok = True

    def check(name, condition, detail=""):
        nonlocal ok
        print(("OK   " if condition else "FAIL ") + name + ("" if condition else " " + str(detail)))
        if not condition:
            ok = False

    status_path = os.path.join(tmp, "state", "status.json")
    check("the status file was written", os.path.exists(status_path), status_path)
    check("the bot analysed the problem", "analysis:" in proc.stdout, proc.stdout[-400:])
    check("the analysis says instagram is dead", "instagram=dead" in proc.stdout, proc.stdout[-400:])
    check("the analysis reads the platform", "platform:" in proc.stdout, proc.stdout[-400:])
    check("the bot kept running instead of dying", "run finished" in proc.stdout, proc.stdout[-300:])
    if os.path.exists(status_path):
        with open(status_path, "r", encoding="utf-8") as fh:
            print("status:", json.load(fh))

    print("RESULT:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
