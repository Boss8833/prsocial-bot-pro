"""Command line entry point: doctor | login | tasks | run | status."""
from __future__ import annotations

import argparse
import json
import os
import sys

from .auth import login_instagram, login_prsocial
from .browser import find_chromium, launch, save_cookies, seed_cookies
from .config import load_config
from .engine import Engine
from .ledger import Ledger
from .lock import InstanceLock
from .notify import Notifier
from .prsocial import PRSocial
from .util import get_logger, setup_logging

log = get_logger("cli")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="prbot", description="PR.SOCIAL task automation bot")
    p.add_argument("--config", default="config.json", help="path to the JSON config")
    p.add_argument("--log-level", default="INFO")
    p.add_argument("--headful", action="store_true", help="show the browser window (debugging)")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("doctor", help="check environment and connectivity")

    lp = sub.add_parser("login", help="log into pr.social and Instagram and store the session")
    lp.add_argument("--skip-instagram", action="store_true")

    tp = sub.add_parser("tasks", help="list the currently available tasks")
    tp.add_argument("--limit", type=int, default=20)

    rp = sub.add_parser("run", help="run the task loop")
    rp.add_argument("--max-tasks", type=int, default=0)
    rp.add_argument("--max-duration-min", type=int, default=0)
    rp.add_argument("--target-earnings", type=float, default=0.0)
    rp.add_argument("--dry-run", action="store_true", help="pick and start tasks without acting")
    rp.add_argument("--verify-timeout", type=int, default=0, help="seconds to wait for the platform verdict")

    sp = sub.add_parser("resume", help="finish the task left in progress and confirm it")
    sp.add_argument("--verify-timeout", type=int, default=0, help="seconds to wait for the platform verdict")

    sub.add_parser("reconcile", help="match the tasks under review with the ledger and show the money")

    sub.add_parser("status", help="show the local ledger summary")
    sub.add_parser("account", help="show balance, restriction state and task counters")
    sub.add_parser("export-cookies", help="save the current session cookies to state/cookies.json")

    ip = sub.add_parser("import-cookies", help="import state/cookies.json into the browser profile again")
    ip.add_argument("--force", action="store_true", help="overwrite the cookies the profile already has")

    ss = sub.add_parser("set-instagram-session",
                         help="store a fresh instagram sessionid and use it right away")
    ss.add_argument("sessionid", help="the value of the sessionid cookie of the instagram account")

    sp_tok = sub.add_parser("set-pr-token",
                            help="store a pr.social token cookie and verify/persist the session")
    sp_tok.add_argument("token", help="the value of the pr.social token cookie")

    st = sub.add_parser("set-tokens",
                        help="store pr.social token and instagram sessionid, log in and persist session")
    st.add_argument("--pr", default="", help="pr.social token cookie value")
    st.add_argument("--ig", default="", help="instagram sessionid cookie value")
    st.add_argument("--no-verify", action="store_true", help="skip live browser login verification")

    return p


# commands that only look at the platform: they get their own
# browser profile so they can run while the bot is working
READ_ONLY = ("account", "reconcile", "tasks")


def _prepare(ctx, headful: bool, profile: str = "browser"):
    state_dir = ctx.state_dir
    profile_dir = ctx.session_dir(profile)
    playwright, context = launch(ctx, profile_dir, headless=False if headful else None)
    page = context.pages[0] if context.pages else context.new_page()
    return playwright, context, page, state_dir


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    setup_logging(args.log_level, os.path.join(os.path.abspath(args.config) + ".log"))
    try:
        ctx = load_config(args.config)
    except FileNotFoundError as exc:
        print("config error: %s" % exc)
        return 2

    if args.cmd == "doctor":
        chromium = find_chromium()
        print("config      : %s" % args.config)
        print("summary     : %s" % ctx.summary())
        print("chromium    : %s" % (chromium or "NOT FOUND"))
        print("state dir   : %s" % ctx.state_dir)
        problems = ctx.validate()
        if problems:
            print("missing     :")
            for p in problems:
                print("   - %s" % p)
        else:
            print("credentials : OK")
        return 0 if chromium and not problems else 1

    notifier = Notifier(ctx.get("notify.telegram_token", ""), ctx.get("notify.telegram_chat_id", ""))
    ledger = Ledger(os.path.join(ctx.state_dir, "ledger.sqlite3"))
    playwright = context = page = None
    # one lock for the whole state directory: two browsers on one profile
    # corrupt it
    lock = InstanceLock(os.path.join(ctx.state_dir, "bot.lock"))
    try:
        if args.cmd == "status":
            stats = ledger.stats()
            print(json.dumps(stats, indent=2, ensure_ascii=False))
            for row in ledger.recent(20):
                print("  %-10s %-8s %-24s $%.4f  %s" % (
                    row["status"], row["network"], row["target"], row["reward"] or 0,
                    (row["detail"] or "")[:60]))
            return 0

        if args.cmd == "set-instagram-session":
            # the cookie file is enough: a bot that is already running picks
            # the new session up by itself, so no browser is needed here
            cookie_file = str(ctx.get("browser.cookies_file") or
                              os.path.join(ctx.state_dir, "cookies.json"))
            cookies = []
            if os.path.exists(cookie_file):
                try:
                    with open(cookie_file, "r", encoding="utf-8") as fh:
                        cookies = json.load(fh)
                except Exception as exc:  # noqa: BLE001
                    print("could not read %s: %s" % (cookie_file, exc))
                    cookies = []
            cookies = [c for c in cookies
                       if not (c.get("name") == "sessionid" and "instagram" in (c.get("domain") or ""))]
            cookies.append({
                "name": "sessionid", "value": args.sessionid, "domain": ".instagram.com",
                "path": "/", "secure": True,
            })
            os.makedirs(os.path.dirname(os.path.abspath(cookie_file)), exist_ok=True)
            with open(cookie_file, "w", encoding="utf-8") as fh:
                json.dump(cookies, fh, indent=2)
            os.chmod(cookie_file, 0o600)
            # the sidecar file keeps the newest session id as well, so the bot
            # can restore the session by itself when the browser loses it
            try:
                from .browser import save_sessionid, sessionid_path

                save_sessionid(cookies, sessionid_path(cookie_file))
            except Exception:  # noqa: BLE001
                pass
            print("sessionid stored in %s" % cookie_file)
            if not lock.acquire(wait_sec=0):
                print("a bot is already running - it will use the new session by itself")
                return 0
            playwright, context, page, state_dir = _prepare(ctx, args.headful)
            seed_cookies(context, cookie_file, mode="always")
            tab = context.new_page()
            ok = login_instagram(tab, ctx, notifier, state_dir)
            tab.close()
            print("instagram session : %s" % ("OK" if ok else "not valid"))
            return 0 if ok else 1

        if args.cmd in ("set-pr-token", "set-tokens"):
            pr_tok = str(getattr(args, "token", "") or getattr(args, "pr", "") or "").strip()
            ig_sid = str(getattr(args, "ig", "") or "").strip()
            for prefix in ("token=", "sessionid="):
                if pr_tok.startswith(prefix):
                    pr_tok = pr_tok[len(prefix):].strip()
                if ig_sid.startswith(prefix):
                    ig_sid = ig_sid[len(prefix):].strip()
            cookie_file = str(ctx.get("browser.cookies_file") or
                              os.path.join(ctx.state_dir, "cookies.json"))
            cookies = []
            if os.path.exists(cookie_file):
                try:
                    with open(cookie_file, "r", encoding="utf-8") as fh:
                        cookies = json.load(fh)
                except Exception:  # noqa: BLE001
                    cookies = []
            if pr_tok:
                cookies = [c for c in cookies
                           if not (c.get("name") == "token" and "pr.social" in (c.get("domain") or ""))]
                cookies.append({
                    "name": "token", "value": pr_tok, "domain": ".pr.social",
                    "path": "/", "secure": True, "sameSite": "Lax",
                })
            if ig_sid:
                cookies = [c for c in cookies
                           if not (c.get("name") == "sessionid" and "instagram" in (c.get("domain") or ""))]
                cookies.append({
                    "name": "sessionid", "value": ig_sid, "domain": ".instagram.com",
                    "path": "/", "httpOnly": True, "secure": True, "sameSite": "Lax",
                })
            os.makedirs(os.path.dirname(os.path.abspath(cookie_file)), exist_ok=True)
            with open(cookie_file, "w", encoding="utf-8") as fh:
                json.dump(cookies, fh, indent=2)
            os.chmod(cookie_file, 0o600)
            if ig_sid:
                try:
                    from .browser import save_sessionid, sessionid_path

                    save_sessionid(cookies, sessionid_path(cookie_file))
                except Exception:  # noqa: BLE001
                    pass
            print("tokens stored in %s" % cookie_file)
            if getattr(args, "no_verify", False):
                return 0
            if not lock.acquire(wait_sec=0):
                print("a bot is already running - it will use the updated cookies")
                return 0
            playwright, context, page, state_dir = _prepare(ctx, args.headful)
            seed_cookies(context, cookie_file, mode="always")
            ok_pr = True
            ok_ig = True
            if pr_tok:
                ok_pr = login_prsocial(page, ctx, notifier, state_dir)
                print("pr.social session : %s" % ("OK" if ok_pr else "not valid"))
            if ig_sid:
                tab = context.new_page()
                ok_ig = login_instagram(tab, ctx, notifier, state_dir)
                tab.close()
                print("instagram session : %s" % ("OK" if ok_ig else "not valid"))
            save_cookies(context, cookie_file)
            return 0 if (ok_pr and ok_ig) else 1

        read_only = args.cmd in READ_ONLY
        if read_only:
            # a separate profile: the bot keeps working, nothing collides
            playwright, context, page, state_dir = _prepare(ctx, args.headful, "browser-read")
        else:
            if not lock.acquire(wait_sec=float(ctx.get("runner.lock_wait_sec", 0))):
                print("another bot instance is already running on %s" % ctx.state_dir)
                return 3
            playwright, context, page, state_dir = _prepare(ctx, args.headful)
        prs = PRSocial(page, ctx, notifier, state_dir)

        if args.cmd == "export-cookies":
            cookies = []
            for pg in context.pages:
                try:
                    cookies.extend(context.cookies())
                except Exception:  # noqa: BLE001
                    pass
            target = os.path.abspath(ctx.get("browser.cookies_file") or os.path.join(state_dir, "cookies.json"))
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with open(target, "w", encoding="utf-8") as fh:
                json.dump(cookies, fh, indent=2)
            print("exported %d cookies -> %s" % (len(cookies), target))
            return 0

        if args.cmd == "import-cookies":
            cookie_file = str(ctx.get("browser.cookies_file") or "")
            count = seed_cookies(
                context, cookie_file, mode="always" if args.force else "missing_only"
            )
            print("imported %d cookies from %s" % (count, cookie_file))
            return 0

        if args.cmd == "login":
            ok_pr = login_prsocial(page, ctx, notifier, state_dir)
            ok_ig = True
            if not args.skip_instagram:
                tab = context.new_page()
                ok_ig = login_instagram(tab, ctx, notifier, state_dir)
                tab.close()
            print("pr.social login : %s" % ("OK" if ok_pr else "FAILED"))
            print("instagram login : %s" % ("OK" if ok_ig else "FAILED"))
            return 0 if (ok_pr and ok_ig) else 1

        if args.cmd == "tasks":
            if not login_prsocial(page, ctx, notifier, state_dir):
                return 1
            prs.open_tasks(wait_cards=True, max_scrolls=0)
            res = prs.fetch_task_batch(
                min_reward=float(ctx.get("runner.min_reward", 0.0) or 0.0),
                networks=ctx.get("runner.networks"),
                limit=max(1, int(args.limit or 20)),
            )
            cards = res.get("cards") or []
            stats = res.get("stats") or {}
            for card in cards[: args.limit]:
                print("%-9s %-9s %-10s %-20s %s" % (
                    card.get("status"), card.get("price"), card.get("network"),
                    (card.get("handles") or [""])[0], (card.get("snippet") or "")[:60]))
            print(
                "batch source=%s raw=%d eligible=%d shown=%d"
                % (res.get("source"), stats.get("raw", 0), stats.get("eligible", 0), len(cards))
            )
            if not cards:
                print("diagnostic  : %s" % prs.task_cards_diagnostic())
            return 0

        if args.cmd == "account":
            if not login_prsocial(page, ctx, notifier, state_dir):
                return 1
            prs.open_my_tasks()
            data = prs.my_tasks()
            print("balance    : $%.4f" % prs.balance())
            print("restricted : %s" % (data.get("restriction") or "no"))
            print("counters   : %s" % json.dumps(data.get("counters", {}), ensure_ascii=False))
            print("tasks:")
            for card in data.get("cards", [])[:12]:
                print("  %-12s %-22s %-26s $%.4f" % (
                    card.get("status"), card.get("handle"), (card.get("type") or "")[:26],
                    float(card.get("reward") or 0)))
            return 0

        if args.cmd == "reconcile":
            if not login_prsocial(page, ctx, notifier, state_dir):
                return 1
            engine = Engine(ctx, prs, context, notifier, ledger, state_dir)
            paid = engine.reconcile_reviews()
            stats = ledger.stats()
            print("paid now    : %d" % paid)
            print("ledger      : %s" % json.dumps(stats, ensure_ascii=False))
            print("balance     : $%.4f" % prs.balance())
            return 0

        if args.cmd == "resume":
            if not login_prsocial(page, ctx, notifier, state_dir):
                return 1
            # the instagram session is only needed when a task still needs an
            # action, the engine logs in lazily in that case
            if args.verify_timeout:
                ctx.data.setdefault("runner", {})["verify_timeout_sec"] = args.verify_timeout
            engine = Engine(ctx, prs, context, notifier, ledger, state_dir)
            handled = engine.resume_pending()
            print("resumed tasks: %d" % handled)
            print("balance      : $%.4f" % prs.balance())
            return 0

        if args.cmd == "run":
            if not login_prsocial(page, ctx, notifier, state_dir):
                return 1
            ig_cookies = context.cookies("https://www.instagram.com") or []
            has_ig_sid = any(
                str(c.get("name") or "") == "sessionid" and str(c.get("value") or "").strip()
                for c in ig_cookies
            )
            if has_ig_sid:
                log.info("instagram: sessionid cookie present - skipping heavy homepage preload")
            else:
                tab = context.new_page()
                try:
                    ig_ready = login_instagram(tab, ctx, notifier, state_dir)
                except Exception as exc:  # noqa: BLE001
                    # a broken instagram page must never kill the run: the bot
                    # keeps an eye on the tasks and retries the session
                    log.warning("instagram is not ready (%s) - the bot keeps running and retries", exc)
                    ig_ready = False
                if not ig_ready:
                    # the bot stays alive: it keeps an eye on the tasks the
                    # platform is reviewing and retries the session
                    log.warning("instagram is not ready - the bot keeps running and retries")
                tab.close()
            if args.dry_run:
                ctx.data.setdefault("runner", {})["dry_run"] = True
            if args.verify_timeout:
                ctx.data.setdefault("runner", {})["verify_timeout_sec"] = args.verify_timeout
            engine = Engine(ctx, prs, context, notifier, ledger, state_dir)
            engine.run(
                max_tasks=args.max_tasks or int(ctx.get("runner.max_tasks", 0) or 0),
                max_duration_min=args.max_duration_min or int(ctx.get("runner.max_duration_min", 0) or 0),
                target_balance=args.target_earnings,
            )
            return 0
        return 1
    except KeyboardInterrupt:
        log.info("interrupted by user")
        return 130
    except Exception as exc:  # noqa: BLE001
        log.exception("fatal: %s", exc)
        notifier.send("PR.SOCIAL bot crashed: %s" % exc)
        return 1
    finally:
        try:
            # the platform rotates the session cookie while the bot works:
            # the file has to hold the live one, not the one it started with
            if context and args.cmd in ("run", "login", "resume", "set-instagram-session", "set-pr-token", "set-tokens"):
                save_cookies(context, str(ctx.get("browser.cookies_file") or ""))
        except Exception:  # noqa: BLE001
            pass
        try:
            if context:
                context.close()
        except Exception:  # noqa: BLE001
            pass
        try:
            if playwright:
                playwright.stop()
        except Exception:  # noqa: BLE001
            pass
        if lock is not None:
            lock.release()
        ledger.close()


if __name__ == "__main__":
    sys.exit(main())
