#!/usr/bin/env python3
"""CLI entrypoint for the upgraded PR.SOCIAL Worker API v1 bot engine."""

from __future__ import annotations

import argparse
import os
import sys

# Ensure src/ is importable when dropped directly inside prsocial-bot/
ROOT_DIR = os.path.dirname(os.path.abspath(__file__))
SRC_DIR = os.path.join(ROOT_DIR, "src")
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

from prbot.browser import launch, seed_cookies  # noqa: E402
from prbot.config import load_config  # noqa: E402
from prbot.ledger import Ledger  # noqa: E402
from prbot.notify import Notifier  # noqa: E402
from prbot.util import setup_logging  # noqa: E402
from prbot.worker_api import PRSocialWorkerAPI  # noqa: E402
from prbot.worker_engine import WorkerEngine  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="Run PR.SOCIAL bot via Public Worker API v1")
    parser.add_argument("--config", default="config.worker.json", help="Path to worker config JSON")
    parser.add_argument("--mode", choices=["auto", "batch", "single"], default="batch", help="Order pulling mode")
    parser.add_argument("--max-tasks", type=int, default=0, help="Stop after N settled/submitted tasks (0 = continuous)")
    parser.add_argument("--once", action="store_true", help="Run one cycle and exit")
    parser.add_argument("--dry-run", action="store_true", help="Simulate Instagram actions without modifying accounts")
    args = parser.parse_args()

    ctx = load_config(args.config)
    if args.dry_run:
        if isinstance(getattr(ctx, "data", None), dict):
            ctx.data.setdefault("runner", {})["dry_run"] = True

    state_dir = str(ctx.get("state_dir", "./state"))
    os.makedirs(state_dir, exist_ok=True)
    setup_logging(level=os.environ.get("LOG_LEVEL", "INFO"), logfile=os.path.join(state_dir, "worker.log"))

    api_token = os.environ.get("PR_SOCIAL_API_KEY", "").strip()
    if not api_token:
        print("ERROR: PR_SOCIAL_API_KEY environment variable is required.", file=sys.stderr)
        return 1

    api = PRSocialWorkerAPI(
        api_token=api_token,
        program_header=os.environ.get("PR_SOCIAL_PROGRAM", "").strip() or None,
    )
    notifier = Notifier(
        token=(
            os.environ.get("PRBOT_TELEGRAM_TOKEN")
            or os.environ.get("TELEGRAM_TOKEN")
            or str(ctx.get("notify.telegram_token", ""))
        ),
        chat_id=(
            os.environ.get("PRBOT_TELEGRAM_CHAT_ID")
            or os.environ.get("TELEGRAM_CHAT_ID")
            or str(ctx.get("notify.telegram_chat_id", ""))
        ),
    )
    ledger = Ledger(os.path.join(state_dir, "ledger.db"))

    profile_dir = os.path.join(state_dir, "ig_profile")
    pw, context = launch(ctx, profile_dir)
    try:
        cookies_file = str(ctx.get("browser.cookies_file", os.path.join(state_dir, "cookies.json")))
        if os.path.exists(cookies_file):
            seed_cookies(context, cookies_file, mode=str(ctx.get("browser.seed_mode", "missing_only")))

        engine = WorkerEngine(
            ctx=ctx,
            api=api,
            context=context,
            notifier=notifier,
            ledger=ledger,
            state_dir=state_dir,
            mode=args.mode,
        )
        engine.run(max_tasks=args.max_tasks, once=args.once)
    finally:
        try:
            context.close()
        except Exception:  # noqa: BLE001
            pass
        try:
            pw.stop()
        except Exception:  # noqa: BLE001
            pass
        ledger.close()

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
