"""24/7 Worker API v1 execution engine for Boss8833/prsocial-bot-pro.

Replaces browser scraping of pr.social (prsocial.py + js/*.js + Turnstile) with
direct PR.SOCIAL Worker API calls while reusing the existing Instagram executor
(instagram.py) in a single low-memory browser tab.

Designed for continuous uninterrupted uptime:
  - Batch-first pulling (/getOrders + /report) in both 'batch' and 'auto' modes
    (including single-account setups); 'single' (/getOrder + /check) only when explicitly set.
  - Pre-flight /health + Redis readiness check before each cycle.
  - Automatic Instagram confirmation exam (/accounts/confirm?post=1).
  - Automatic Instagram pace checks (/accounts/limits) before pulling orders.
  - Strict 600s TTL guard, /ignore for transient issues, /cancel for dead links.
  - Atomic status.json heartbeat + graceful SIGTERM/SIGINT exit.
"""

from __future__ import annotations

import gc
import json
import os
import signal
import time
from typing import Any, Optional

from .auth import login_instagram
from .instagram import follow, last_issue as ig_last_issue, like_post
from .ledger import Ledger
from .notify import Notifier
from .util import get_logger, sleep_jitter, utcnow_iso
from .worker_api import PRSocialWorkerAPI, normalize_identity

log = get_logger("worker_engine")

SUPPORTED_ACTIONS = {"follow", "like"}
ASSIGNMENT_SAFETY_MARGIN_SEC = 45
UNAVAILABLE_ISSUES = {"unavailable", "not_found"}


def _atomic_write_json(path: str, payload: dict[str, Any]) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = f"{path}.tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def _best_service_reward(service: dict[str, Any]) -> float:
    base = float(service.get("reward") or 0.0)
    rates = service.get("rates")
    if isinstance(rates, list) and rates:
        valid = [float(r.get("reward") or 0.0) for r in rates if isinstance(r, dict)]
        if valid:
            return max(base, max(valid))
    return base


class WorkerEngine:
    """Runs Instagram tasks driven exclusively by PR.SOCIAL Public API v1."""

    def __init__(
        self,
        ctx: Any,
        api: PRSocialWorkerAPI,
        context: Any,
        notifier: Notifier,
        ledger: Ledger,
        state_dir: str,
        mode: str = "auto",
    ) -> None:
        self.ctx = ctx
        self.api = api
        self.context = context
        self.notifier = notifier
        self.ledger = ledger
        self.state_dir = state_dir
        self.mode = mode if mode in {"auto", "batch", "single"} else "auto"

        self.runner = ctx.get("runner", {}) or {}
        self.ig_base = str(ctx.get("instagram.base_url", "https://www.instagram.com")).rstrip("/")
        self.status_path = os.path.join(state_dir, str(self.runner.get("status_file", "status.json")))

        self._stop_requested = False
        self._ig_page = None
        self._ig_ready = False
        self._ig_streak = 0
        self._done = 0
        self._on_check = 0
        self._errors = 0
        self._last_error = ""
        self._last_target = ""
        self._started_at = time.time()
        self._last_services_sync = 0.0
        self._cached_services: list[dict[str, Any]] = []
        self._disabled_services: set[int] = set()
        self._consecutive_errors = 0

        signal.signal(signal.SIGTERM, self._handle_signal)
        signal.signal(signal.SIGINT, self._handle_signal)

    def _handle_signal(self, signum: int, _frame: Any) -> None:
        log.info("Received signal %s; shutting down gracefully after current task.", signum)
        self._stop_requested = True

    # --------------------------------------------------------------- status/hb
    def _write_status(self, state: str, note: str = "", extra: Optional[dict[str, Any]] = None) -> None:
        payload: dict[str, Any] = {
            "engine": "worker_api_v1",
            "mode": self.mode,
            "state": state,
            "note": note,
            "done": self._done,
            "on_check": self._on_check,
            "errors": self._errors,
            "last_target": self._last_target,
            "last_error": self._last_error,
            "uptime_sec": int(time.time() - self._started_at),
            "updated_at": utcnow_iso(),
        }
        if extra:
            payload.update(extra)
        try:
            _atomic_write_json(self.status_path, payload)
        except Exception as exc:  # noqa: BLE001
            log.warning("Failed to write status.json: %s", exc)

    # ------------------------------------------------------------ instagram tab
    def _ensure_ig_page(self) -> Any:
        if self._ig_page is not None:
            try:
                if not self._ig_page.is_closed():
                    return self._ig_page
            except Exception:  # noqa: BLE001
                self._ig_page = None

        page = self.context.new_page()
        page.set_default_timeout(30000)
        self._ig_page = page
        return page

    def _ensure_ig_login(self) -> bool:
        if self._ig_ready:
            return True
        page = self._ensure_ig_page()
        ok = login_instagram(page, self.ctx, self.notifier, self.state_dir)
        self._ig_ready = bool(ok)
        if not ok:
            self._last_error = "instagram_login_required"
            self.notifier.send("PR.SOCIAL Worker: يلزم إعادة تسجيل الدخول إلى حساب إنستغرام.", urgent=True)
        return self._ig_ready

    # ------------------------------------------------------------ fleet & sync
    def _configured_accounts(self) -> list[str]:
        raw_list = self.ctx.get("worker.accounts", None)
        names: list[str] = []
        if isinstance(raw_list, list):
            names.extend(normalize_identity(str(x), "instagram") for x in raw_list if str(x).strip())
        env_primary = normalize_identity(os.environ.get("PRBOT_IG_USERNAME", ""), "instagram")
        if env_primary and env_primary not in names:
            names.insert(0, env_primary)
        primary = normalize_identity(str(self.ctx.get("instagram.username", "")), "instagram")
        if primary and primary not in names:
            names.insert(0, primary)
        return [n for n in names if n]

    def _sync_accounts(self) -> list[str]:
        configured = self._configured_accounts()
        if configured:
            res = self.api.add_accounts("instagram", configured)
            if res.get("error"):
                log.warning("add_accounts warning: %s", res.get("error"))
            else:
                log.info(
                    "Accounts synced | added=%s already=%s total_active=%s",
                    res.get("added", 0),
                    res.get("already_yours", 0),
                    res.get("total_active", 0),
                )

        listed = self.api.list_accounts(platform="instagram", status="active", limit=500)
        if listed.get("error"):
            log.warning("list_accounts error: %s", listed.get("error"))
            return configured

        active = [
            str(acc.get("username", "")).strip()
            for acc in (listed.get("accounts") or [])
            if acc.get("status") == "active" and acc.get("check_status") != "failed" and acc.get("username")
        ]
        return active

    def _maybe_confirm_instagram(self, accounts: list[str]) -> set[str]:
        """Ensure unconfirmed Instagram accounts take their exam post when needed."""
        confirmed: set[str] = set()
        if not accounts:
            return confirmed

        res = self.api.confirm_accounts(usernames=accounts)
        if res.get("error"):
            return set(accounts)

        if res.get("required") is False:
            return set(accounts)

        for item in res.get("accounts") or []:
            username = normalize_identity(str(item.get("username", "")), "instagram")
            state = str(item.get("state", "none"))
            if state == "confirmed":
                confirmed.add(username)
                continue
            if state == "checking":
                wait = float(item.get("retry_after") or 60)
                self.api.mark_account_cooldown(username, wait)
                continue
            if state == "failed":
                wait = float(item.get("retry_after") or 120)
                if wait > 0:
                    self.api.mark_account_cooldown(username, wait)
                continue

            # Waiting for a specific confirmation post
            post_url = str(item.get("post_url") or "")
            if state == "waiting" and post_url:
                if self._ensure_ig_login() and self._execute_action("like", post_url):
                    log.info("Liked confirmation exam post for @%s", username)
                    self.api.mark_account_cooldown(username, 60)
                continue

            # If state == 'none', try requesting our post when no like orders are open
            if state == "none" and not any(s.get("action") == "like" and int(s.get("available") or 0) > 0 for s in self._cached_services):
                post_res = self.api.confirm_accounts(usernames=[username], post=True)
                for p in post_res.get("accounts") or []:
                    purl = str(p.get("post_url") or "")
                    if purl and self._ensure_ig_login() and self._execute_action("like", purl):
                        log.info("Liked platform confirm post for @%s", username)
                        self.api.mark_account_cooldown(username, 60)

        return confirmed

    def _ready_accounts_by_action(self, accounts: list[str]) -> dict[str, list[str]]:
        """Filter accounts using /accounts/limits so we never hit rate/pace walls."""
        ready_follow: list[str] = []
        ready_like: list[str] = []
        if not accounts:
            return {"follow": ready_follow, "like": ready_like}

        res = self.api.account_limits(usernames=accounts)
        if res.get("error") or res.get("limited") is False:
            # No pace restriction active
            base = [a for a in accounts if self.api.account_wait_sec(a) <= 0]
            return {"follow": base, "like": list(base)}

        by_user = {normalize_identity(str(x.get("username", "")), "instagram"): x for x in (res.get("accounts") or [])}
        for username in accounts:
            if self.api.account_wait_sec(username) > 0:
                continue
            info = by_user.get(username)
            if not info:
                ready_follow.append(username)
                ready_like.append(username)
                continue
            like_wait = float((info.get("like") or {}).get("wait") or 0)
            follow_wait = float((info.get("follow") or {}).get("wait") or 0)
            if like_wait <= 0:
                ready_like.append(username)
            if follow_wait <= 0:
                ready_follow.append(username)

        return {"follow": ready_follow, "like": ready_like}

    def _refresh_services(self, force: bool = False) -> list[dict[str, Any]]:
        now = time.time()
        if not force and self._cached_services and (now - self._last_services_sync) < 45:
            return self._cached_services

        res = self.api.services()
        if res.get("error"):
            log.warning("services error: %s", res.get("error"))
            return self._cached_services

        raw = res.get("services") or []
        min_reward = float(self.runner.get("min_reward") or 0.0)
        filtered: list[dict[str, Any]] = []
        for s in raw:
            if not isinstance(s, dict):
                continue
            sid = int(s.get("service_id") or 0)
            if sid <= 0 or sid in self._disabled_services:
                continue
            if str(s.get("platform", "")).lower() != "instagram":
                continue
            action = str(s.get("action", "")).lower()
            if action not in SUPPORTED_ACTIONS:
                continue
            if int(s.get("available") or 0) <= 0:
                continue
            if _best_service_reward(s) < min_reward:
                continue
            filtered.append(s)

        # Highest effective reward first, then most available slots
        filtered.sort(key=lambda s: (_best_service_reward(s), int(s.get("slots") or s.get("available") or 0)), reverse=True)
        self._cached_services = filtered
        self._last_services_sync = now
        return filtered

    # ------------------------------------------------------------ task actions
    def _execute_action(self, action: str, url: str) -> bool:
        if self.runner.get("dry_run"):
            log.info("[DRY RUN] %s -> %s", action, url)
            return True

        page = self._ensure_ig_page()
        timeout_sec = int(self.runner.get("action_timeout_sec") or 45)
        self._last_target = url

        if action == "follow":
            return bool(follow(page, url, self.ig_base, timeout_sec=timeout_sec))
        if action == "like":
            return bool(like_post(page, url, timeout_sec=timeout_sec))
        return False

    def _settle_outcome(self, mode_used: str, completed_pairs: list[dict[str, Any]]) -> None:
        if not completed_pairs:
            return
        if mode_used == "batch":
            res = self.api.report_batch(completed_pairs)
            if res.get("error"):
                log.warning("report_batch failed (%s); falling back to single /check", res.get("error"))
                for pair in completed_pairs:
                    self._record_single_check(pair["order_id"], pair["account"], pair.get("reward", 0.0))
                return
            for item in res.get("results") or []:
                oid = int(item.get("order_id") or 0)
                acct = str(item.get("account") or "")
                if item.get("ok"):
                    status = "under_review" if item.get("status") == "on_check" else "completed"
                    if status == "under_review":
                        self._on_check += 1
                    else:
                        self._done += 1
                    self._consecutive_errors = 0
                    log.info("Order #%s (@%s) -> %s", oid, acct, status)
                else:
                    self._errors += 1
                    log.warning("Order #%s (@%s) report error: %s", oid, acct, item.get("error"))
            return

        for pair in completed_pairs:
            self._record_single_check(pair["order_id"], pair["account"], pair.get("reward", 0.0))

    def _record_single_check(self, order_id: int, account: str, reward: float = 0.0) -> None:
        res = self.api.check(order_id, account)
        if res.get("ok"):
            if res.get("status") == "on_check":
                self._on_check += 1
                log.info("Order #%s (@%s) submitted -> on_check (reward=$%s)", order_id, account, res.get("reward", reward))
            else:
                self._done += 1
                log.info("Order #%s (@%s) paid -> $%s", order_id, account, res.get("reward", reward))
            self._consecutive_errors = 0
        else:
            self._errors += 1
            self._last_error = str(res.get("error") or "check_failed")
            log.warning("Order #%s (@%s) /check error: %s", order_id, account, self._last_error)

    def _process_orders(self, service: dict[str, Any], orders: list[dict[str, Any]], mode_used: str, ttl: int) -> None:
        action = str(service.get("action") or "follow").lower()
        delay_min = float(self.runner.get("delay_min_sec") or 15)
        delay_max = max(delay_min, float(self.runner.get("delay_max_sec") or 22))
        assigned_at = time.time()
        completed_batch: list[dict[str, Any]] = []

        sid = int(service.get("service_id") or 0)
        for idx, order in enumerate(orders, start=1):
            if self._stop_requested:
                break

            oid = int(order.get("order_id") or order.get("id") or 0)
            url = str(order.get("url") or "")
            raw_acct = str(order.get("account") or order.get("account_identity") or "")
            acct = normalize_identity(raw_acct, "instagram")
            reward = float(order.get("reward") or service.get("reward") or 0.0)
            if not oid or not url or not acct:
                continue

            self._write_status("running", f"{mode_used} sid={sid} {idx}/{len(orders)} @{acct}")

            # Guard against expired 600s assignment TTL
            remaining = ttl - (time.time() - assigned_at)
            if remaining < ASSIGNMENT_SAFETY_MARGIN_SEC:
                log.warning("Skipping order #%s: only %.0fs left in TTL", oid, remaining)
                self.api.ignore(oid, acct)
                continue

            if not self._ensure_ig_login():
                self.api.ignore(oid, acct)
                break

            ok = self._execute_action(action, url)
            if ok:
                self._ig_streak += 1
                completed_batch.append({"order_id": oid, "account": acct, "reward": reward})
                if mode_used == "single":
                    self._settle_outcome("single", completed_batch)
                    completed_batch.clear()
            else:
                issue = ig_last_issue()
                self._consecutive_errors += 1
                self._errors += 1
                self._last_error = issue or "action_failed"
                if issue in UNAVAILABLE_ISSUES:
                    log.info("Canceling broken/private link order #%s (%s)", oid, issue)
                    self.api.cancel(oid, acct)
                else:
                    log.info("Ignoring order #%s (%s)", oid, issue or "transient")
                    self.api.ignore(oid, acct)

                if issue in {"login", "challenge"}:
                    self._ig_ready = False
                    self.notifier.send(f"PR.SOCIAL Worker: تنبيه إنستغرام ({issue}). تم إيقاف المهمة مؤقتاً.", urgent=True)
                    break
                if issue == "rate_limited":
                    cd = float(self.runner.get("ig_rate_limit_cooldown_sec") or 900)
                    self.api.mark_account_cooldown(acct, cd)
                    self.notifier.send(f"PR.SOCIAL Worker: تقييد مؤقت على @{acct} لمدة {int(cd)} ثانية.")
                    break

            # Recommended anti-ban pause between actions
            break_every = int(self.runner.get("ig_break_every") or 15)
            if break_every > 0 and self._ig_streak > 0 and self._ig_streak % break_every == 0:
                pause = float(self.runner.get("ig_break_sec") or 45)
                log.info("Anti-ban rest pause %.0fs after %d actions", pause, self._ig_streak)
                time.sleep(pause)
            else:
                sleep_jitter(delay_min, delay_max)

        # Report any remaining completed batch items even during shutdown
        if completed_batch:
            self._settle_outcome(mode_used, completed_batch)

    # ---------------------------------------------------------------- main loop
    def run(self, max_tasks: int = 0, once: bool = False) -> None:
        log.info("Starting PR.SOCIAL Worker API Engine (mode=%s)", self.mode)
        self._write_status("starting")

        accounts = self._sync_accounts()
        if not accounts:
            self._write_status("stopped", "لا توجد حسابات إنستغرام نشطة مرتبطة بالمفتاح.")
            self.notifier.send("PR.SOCIAL Worker: لا توجد حسابات نشطة مرتبطة بالمفتاح.", urgent=True)
            return

        idle_poll = max(15.0, float(self.runner.get("idle_poll_sec") or 60))

        while not self._stop_requested:
            # 1. Verify API & Redis health
            h = self.api.health()
            if not h.get("ok") or h.get("redis") is False:
                self._write_status("waiting_api", str(h.get("error") or "redis_down"))
                log.warning("API health not ready (%s); retrying in 30s", h)
                time.sleep(30)
                continue

            # 2. Refresh open Instagram services
            services = self._refresh_services()
            if not services:
                self._write_status("idle", "لا توجد خدمات إنستغرام متاحة حالياً")
                time.sleep(idle_poll)
                if once:
                    break
                continue

            # 3. Ensure Instagram accounts are confirmed + respect pace limits
            confirmed = self._maybe_confirm_instagram(accounts)
            ready_map = self._ready_accounts_by_action(list(confirmed or accounts))

            did_work = False
            for service in services:
                if self._stop_requested:
                    break
                sid = int(service["service_id"])
                action = str(service.get("action") or "").lower()
                if self.api.service_wait_sec(sid) > 0:
                    continue

                candidates = [a for a in ready_map.get(action, []) if self.api.account_wait_sec(a, sid) <= 0]
                if not candidates:
                    continue

                # Always pull in batch (/getOrders) for both 'batch' and 'auto' modes
                # (including single-account setups); use /getOrder only when mode == 'single'.
                use_batch = self.mode != "single"

                if use_batch:
                    raw_bs = os.environ.get("PR_SOCIAL_BATCH_SIZE") or self.runner.get("batch_size") or 10
                    try:
                        desired_batch = max(1, min(200, int(raw_bs)))
                    except (TypeError, ValueError):
                        desired_batch = 10
                    count = min(200, max(len(candidates), desired_batch))
                    if max_tasks > 0:
                        left = max(1, max_tasks - (self._done + self._on_check))
                        count = min(count, left)
                    log.info("Pulling batch getOrders(sid=%s, action=%s, count=%d, accts=%d)", sid, action, count, len(candidates))
                    res = self.api.get_orders(sid, count=count)
                    err = res.get("error")
                    if err:
                        if err == "service_not_for_software":
                            self._disabled_services.add(sid)
                        log.info("getOrders(sid=%s, count=%d) -> %s (retry_after=%s)", sid, count, err, res.get("retry_after"))
                        continue
                    orders = res.get("orders")
                    if not isinstance(orders, list):
                        alt = res.get("response") or res.get("items") or res.get("data")
                        orders = alt if isinstance(alt, list) else []
                    if orders:
                        did_work = True
                        log.info("getOrders(sid=%s) returned %d order(s) (ttl=%ss)", sid, len(orders), res.get("ttl") or 600)
                        self._write_status("running", f"batch sid={sid} count={len(orders)}")
                        self._process_orders(service, orders, "batch", int(res.get("ttl") or 600))
                        break
                    log.info("getOrders(sid=%s, count=%d) -> 0 orders (keys=%s)", sid, count, sorted(res.keys()))
                else:
                    acct = candidates[0]
                    res = self.api.get_order(sid, acct)
                    err = res.get("error")
                    if err:
                        if err == "service_not_for_software":
                            self._disabled_services.add(sid)
                        log.info("getOrder(sid=%s, acct=%s) -> %s (retry_after=%s)", sid, acct, err, res.get("retry_after"))
                        continue
                    order_obj = res.get("response")
                    if isinstance(order_obj, dict) and order_obj.get("id"):
                        did_work = True
                        self._write_status("running", f"single sid={sid} order={order_obj.get('id')}")
                        self._process_orders(service, [order_obj], "single", 600)
                        break

            gc.collect()

            if max_tasks > 0 and (self._done + self._on_check) >= max_tasks:
                log.info("Reached max_tasks=%d; stopping cleanly.", max_tasks)
                break

            if once:
                break

            if not did_work:
                log.info(
                    "No batch orders fetched this round (services=%d ready_follow=%d ready_like=%d) — sleeping %.0fs",
                    len(services),
                    len(ready_map.get("follow", [])),
                    len(ready_map.get("like", [])),
                    min(idle_poll, 60.0),
                )
                self._write_status("idle", "بانتظار طلبات جديدة بالدفعة أو انتهاء فترات التهدئة")
                time.sleep(min(idle_poll, 60.0))

        self._write_status("stopped", "تم الإيقاف بشكل آمن")
        self.notifier.summary({"completed": self._done, "failed": self._errors, "earned": 0, "pending": self._on_check}, "Worker API v1")
