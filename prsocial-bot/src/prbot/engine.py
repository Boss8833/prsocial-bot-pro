"""The task loop: pick -> start -> act on Instagram -> confirm -> verify -> record."""
from __future__ import annotations

import gc
import json
import os
import re
import time
from typing import Any, Optional

from . import brain
from .auth import login_instagram
from .instagram import follow, last_issue as ig_last_issue, like_post
from .ledger import Ledger
from .locators import Spec, click_safe, find_first
from .notify import Notifier
from .prsocial import PRSocial
from .util import get_logger, price_of, sleep_jitter

log = get_logger("engine")


class Engine:
    def __init__(self, ctx, prs: PRSocial, context, notifier: Notifier, ledger: Ledger, state_dir: str):
        self.ctx = ctx
        self.prs = prs
        self.context = context
        self.notifier = notifier
        self.ledger = ledger
        self.state_dir = state_dir
        self.ig_base = str(ctx.get("instagram.base_url", "https://www.instagram.com")).rstrip("/")
        self.runner = ctx.get("runner", {}) or {}
        self.stop_reason = ""
        self.done_targets: set[str] = set()
        self._ig_ready = False
        self._ig_notified = False
        self.ig_error = ""
        self.ig_source = ""
        self._done = 0
        self._errors = 0
        self._open_tasks = 0
        self._last_target = ""
        self.state = "starting"
        self.reason = ""
        self._refused = False
        self._fast_next_modal: Optional[dict[str, Any]] = None
        self._last_review_state: Optional[dict[str, Any]] = None
        self._last_diagnosis = ""
        self._last_diagnosis_at = 0.0
        self._ig_page = None
        self._follow_times: list[float] = []
        self._ig_streak = 0
        self._last_reconcile_at = 0.0
        self._need_cabinet_check = True
        self._last_mytasks: dict[str, Any] = {}
        self._task_batch: list[dict[str, Any]] = []
        self._temp_skip: dict[str, float] = {}
        self._dumped_empty = False
        # handles of the tasks the platform already holds (running or under
        # review) - they must not be picked from the list again
        self.busy_handles: set[str] = set()
        brain.bind_ledger(ledger)
        for row in ledger.recent(500):
            if row.get("status") == "completed" and row.get("target"):
                self.done_targets.add(str(row["target"]).lower().lstrip("@"))

    # ------------------------------------------------------------------ helpers
    def _new_tab(self):
        page = self.context.new_page()
        page.set_default_timeout(30000)
        return page

    def _get_ig_tab(self):
        """Return a single persistent Instagram tab so pr.social stays live in self.prs.page."""
        single_tab = bool(self.ctx.get("browser.single_tab", False))
        if single_tab:
            return self.prs.page, False
        try:
            if self._ig_page is not None and not self._ig_page.is_closed():
                return self._ig_page, True
        except Exception:  # noqa: BLE001
            self._ig_page = None
        try:
            self._ig_page = self._new_tab()
            return self._ig_page, True
        except Exception:  # noqa: BLE001
            return self.prs.page, False

    def _release_ig_tab(self) -> None:
        """Free Instagram SPA memory right after switching back to PR.SOCIAL when low_memory is enabled."""
        if not bool(self.ctx.get("browser.low_memory", True)):
            return
        pg = self._ig_page
        self._ig_page = None
        if pg is not None:
            try:
                if not pg.is_closed():
                    pg.close()
            except Exception:  # noqa: BLE001
                pass

    def _trim_extra_tabs(self) -> None:
        """Close any stray popup tabs beyond the PR.SOCIAL main tab and persistent IG tab."""
        try:
            keep = {self.prs.page}
            if self._ig_page is not None:
                keep.add(self._ig_page)
            for pg in list(self.context.pages):
                if pg not in keep:
                    try:
                        pg.close()
                    except Exception:  # noqa: BLE001
                        pass
        except Exception:  # noqa: BLE001
            pass

    def _on_prsocial_task_ui(self) -> bool:
        url = (self.prs.page.url or "").lower()
        return (self.prs.base.lower() in url) and ("/tasks" in url or "/my-tasks" in url)

    def _ensure_instagram_session(self, page) -> bool:
        """Fast check that the Instagram tab carries a logged-in session."""
        try:
            page.goto(self.ig_base + "/", wait_until="domcontentloaded")
            page.wait_for_timeout(1500)
            body = (page.inner_text("body") or "").lower()
            if "/accounts/login" in page.url:
                return False
            return not ("log in" in body and "password" in body and "home" not in body)
        except Exception as exc:  # noqa: BLE001
            log.debug("instagram session probe failed: %s", exc)
            return False

    def _cookie_sources(self) -> list[tuple[str, str]]:
        """The cookie files that can bring a session back, best first.

        The primary file comes first, then the spare files of
        browser.cookies_files (a second instagram account is used as a
        backup when the first one is killed), and last the sidecar file
        that keeps the newest session id.
        """
        out: list[tuple[str, str]] = []
        primary = str(self.ctx.get("browser.cookies_file") or "")
        if primary:
            out.append((primary, "always"))
        for extra in (self.ctx.get("browser.cookies_files") or []):
            path = str(extra or "")
            if path and path not in [p for p, _ in out]:
                out.append((path, "always"))
        try:
            from .browser import sessionid_path

            side = sessionid_path(primary) if primary else ""
            if side and os.path.exists(side):
                out.append((side, "always"))
        except Exception:  # noqa: BLE001
            pass
        return out

    def write_status(self, state: str, reason: str = "", **extra) -> None:
        """Write what the bot is doing right now to state/status.json.

        The log is long, the status file is one glance: it tells if the bot
        is working, waiting for the platform to pay the reviews or waiting
        for a live instagram session.
        """
        path = str(self.runner.get("status_file") or "").strip()
        if not path:
            path = os.path.join(self.state_dir, "status.json")
        elif not os.path.isabs(path):
            # a relative path belongs to the state dir of this run, so a
            # test never writes its status into the state of the real bot
            path = os.path.join(self.state_dir, path)
        try:
            stats = self.ledger.stats()
        except Exception:  # noqa: BLE001
            stats = {}
        data = {
            "state": state,
            "reason": reason,
            "when": time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime()),
            "done": self._done,
            "failed": stats.get("failed"),
            "reviewing": stats.get("reviewing"),
            "earned": stats.get("earned"),
            "open_tasks": self._open_tasks,
            "instagram": "ok" if self._ig_ready else "dead",
            "last_task": self._last_target,
        }
        data.update(extra)
        self.state = state
        self.reason = reason
        try:
            tmp = path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(data, fh, indent=2, ensure_ascii=False)
            os.replace(tmp, path)
        except Exception as exc:  # noqa: BLE001
            log.debug("could not write the status file: %s", exc)

    def _wait_until(self, seconds: float, check=None, state: str = "waiting",
                    reason: str = "", step: float = 10.0) -> bool:
        """Wait, but never blindly.

        The condition is checked every few seconds, so the bot goes back to
        work the moment the problem is gone instead of sleeping the whole
        time.  The status file is refreshed on the way, so the reason of
        the wait is always visible.
        """
        deadline = time.time() + max(0.0, float(seconds))
        while True:
            remaining = deadline - time.time()
            if remaining <= 0:
                return False
            if check is not None:
                try:
                    if check():
                        return True
                except Exception as exc:  # noqa: BLE001
                    log.debug("the wait check failed: %s", exc)
            self.write_status(state, reason, waiting_for=round(remaining))
            time.sleep(min(max(1.0, float(step)), remaining))

    def _pending_count(self) -> int:
        try:
            return len(self.prs.pending_tasks())
        except Exception:  # noqa: BLE001
            return 0

    def _skip_set(self) -> set[str]:
        now = time.time()
        expired = [k for k, until in self._temp_skip.items() if until <= now]
        for k in expired:
            del self._temp_skip[k]
        return (
            self.done_targets
            | self.busy_handles
            | self.ledger.suppressed_targets()
            | set(self._temp_skip.keys())
        )

    def _mark_temp_skip(self, handles: list[str], cooldown_sec: float = 120.0) -> None:
        until = time.time() + max(15.0, float(cooldown_sec))
        for h in handles:
            clean = str(h or "").strip().lower().lstrip("@")
            if clean:
                self._temp_skip[clean] = until

    def _remove_from_batch(self, handle: str) -> None:
        clean = str(handle or "").strip().lower().lstrip("@")
        if not clean or not self._task_batch:
            return
        self._task_batch = [
            c for c in self._task_batch
            if str((c.get("handles") or [""])[0] or "").strip().lower().lstrip("@") != clean
        ]

    def _pop_batch_card(self, min_reward: float) -> Optional[dict[str, Any]]:
        if not self._task_batch:
            return None
        skip = self._skip_set()
        while self._task_batch:
            cand = self._task_batch.pop(0)
            handles = [str(h).lower().lstrip("@") for h in (cand.get("handles") or []) if h]
            if not handles:
                continue
            if skip and all(h in skip for h in handles):
                continue
            if price_of(cand.get("price", "")) < min_reward:
                continue
            return cand
        return None

    def _tasks_ready(self) -> bool:
        """True only when a fresh batch contains at least one eligible task."""
        try:
            self.prs.open_tasks(wait_cards=True, max_scrolls=0)
            min_reward = float(self.runner.get("min_reward", 0.0) or 0.0)
            batch_size = max(1, int(self.runner.get("batch_size", 20) or 20))
            res = self.prs.fetch_task_batch(
                min_reward=min_reward,
                networks=self.runner.get("networks"),
                skip_targets=self._skip_set(),
                limit=batch_size,
            )
            cards = res.get("cards") or []
            if cards:
                self._task_batch = list(cards)
                return True
            return False
        except Exception:  # noqa: BLE001
            return False

    def _diagnose(self, headline: str) -> str:
        """Look at the live state and say what blocks the bot.

        The bot does not wait silently: every time it gets stuck it reads
        the platform, the ledger and instagram and writes down what it
        found, so the reason is never a guess.
        """
        now = time.time()
        if self._last_diagnosis and now - self._last_diagnosis_at < 240:
            return self._last_diagnosis
        parts = [headline]
        try:
            self.prs.open_my_tasks()
            data = self.prs.my_tasks()
            counters = data.get("counters", {}) or {}
            parts.append("platform: total=%s running=%s review=%s paid=%s" % (
                counters.get("total"), counters.get("in_progress"),
                counters.get("review"), counters.get("paid")))
            open_cards = [c for c in (data.get("cards") or [])
                          if c.get("status_key") in ("in_progress", "review", "pending")]
            if open_cards:
                parts.append("open: " + ", ".join(
                    "%s(%s)" % (c.get("handle"), c.get("status")) for c in open_cards[:6]))
            else:
                parts.append("no open task on the platform")
        except Exception as exc:  # noqa: BLE001
            parts.append("the platform did not answer: %s" % exc)
        try:
            stats = self.ledger.stats()
            parts.append("ledger: done=%s review=%s failed=%s earned=%s" % (
                stats.get("completed"), stats.get("reviewing"),
                stats.get("failed"), stats.get("earned")))
        except Exception:  # noqa: BLE001
            pass
        parts.append("instagram=%s" % ("ok" if self._ig_ready else "dead"))
        text = " | ".join(parts)
        self._last_diagnosis = text
        self._last_diagnosis_at = now
        log.warning("engine: analysis: %s", text)
        return text

    def _like_from_profile(self, page, profile_url: str) -> bool:
        """Open the first post of a profile and like it."""
        page.goto(profile_url, wait_until="domcontentloaded")
        page.wait_for_timeout(2500)
        try:
            post = page.locator("a[href*='/p/'], a[href*='/reel/']").first
            post.scroll_into_view_if_needed(timeout=8000)
            post.click(timeout=8000)
            page.wait_for_timeout(2500)
            return like_post(page, page.url, timeout_sec=int(self.runner.get("action_timeout_sec", 45)))
        except Exception as exc:  # noqa: BLE001
            log.debug("like from profile failed: %s", exc)
            return False

    def _pace_instagram(self) -> None:
        """Enforce max_follows_per_hour and periodic human micro-breaks."""
        now = time.time()
        self._follow_times = [t for t in self._follow_times if now - t < 3600]
        max_ph = int(self.ctx.get("instagram.max_follows_per_hour", 60) or 0)
        if max_ph > 0 and len(self._follow_times) >= max_ph:
            oldest = self._follow_times[0]
            wait_s = max(15.0, min(1800.0, 3605.0 - (now - oldest)))
            log.info("engine: reached %d IG actions/hour, cooling down %.0fs", max_ph, wait_s)
            self._wait_until(
                wait_s,
                state="cooling_down",
                reason="تهدئة تلقائية لحماية حساب إنستجرام (الحد الساعي للمتابعات)",
                step=15,
            )
            now = time.time()
            self._follow_times = [t for t in self._follow_times if now - t < 3600]

        break_every = int(self.runner.get("ig_break_every", 15) or 0)
        if break_every > 0 and self._ig_streak > 0 and self._ig_streak % break_every == 0:
            break_sec = float(self.runner.get("ig_break_sec", 45) or 45)
            if break_sec > 0:
                log.info("engine: human micro-break %.0fs after %d IG actions", break_sec, self._ig_streak)
                self._wait_until(
                    break_sec,
                    state="working",
                    reason="استراحة قصيرة لحماية حساب إنستجرام قبل المتابعة",
                    step=10,
                )

    def _instagram_action(
        self,
        task_type: str,
        follow_url: str,
        post_url: str,
        text: str = "",
        preopened_page=None,
    ) -> bool:
        """Perform the action the task really asks for on the Instagram tab (reusing link popup when provided)."""
        timeout = int(self.runner.get("action_timeout_sec", 45))
        kind = (task_type or "").strip()
        blob = "%s %s" % (kind, text or "")
        mentions_like = bool(re.search(r"(لايك|إعجاب|تفاعل|منشور|like)", blob, re.I))
        wants_follow = bool(follow_url)
        wants_like = bool(post_url) and (mentions_like or not follow_url)
        if not wants_like and post_url and not follow_url:
            wants_like = True
        log.info("instagram: plan follow=%s like=%s", wants_follow, wants_like)
        self._pace_instagram()
        ok = True
        reused_popup = False
        tab = None
        is_dual = False
        if preopened_page is not None and preopened_page != self.prs.page:
            try:
                if not preopened_page.is_closed():
                    tab = preopened_page
                    self._ig_page = preopened_page
                    is_dual = True
                    reused_popup = True
            except Exception:  # noqa: BLE001
                tab = None
        if tab is None:
            tab, is_dual = self._get_ig_tab()
        if is_dual:
            try:
                tab.bring_to_front()
            except Exception:  # noqa: BLE001
                pass
        try:
            if wants_follow:
                log.info("instagram: follow step for %s", follow_url)
                ok = follow(tab, follow_url, self.ig_base, timeout_sec=timeout, skip_goto=reused_popup)
                if ok:
                    self._follow_times.append(time.time())
                    self._ig_streak += 1
                else:
                    log.warning("follow step did not confirm for %s", follow_url)
                if wants_like and ok:
                    time.sleep(0.4)
            if ok and wants_like and post_url:
                log.info("instagram: like step for %s", post_url)
                ok = like_post(
                    tab,
                    post_url,
                    timeout_sec=timeout,
                    skip_goto=(reused_popup and not wants_follow),
                ) and ok
            elif ok and wants_like and follow_url:
                ok = self._like_from_profile(tab, follow_url) and ok
            elif ok and wants_follow and self.runner.get("like_after_follow"):
                self._like_from_profile(tab, follow_url)
        finally:
            if is_dual:
                self.prs.focus_open_window()
                self._release_ig_tab()
        return ok

    def ensure_instagram(self) -> bool:
        """Make sure the Instagram session is live, probing context cookies before loading IG home."""
        if self._ig_ready:
            return True
        if not self.ig_error:
            try:
                ck_list = self.context.cookies("https://www.instagram.com") or []
                has_sid = any(
                    str(c.get("name") or "") == "sessionid" and str(c.get("value") or "").strip()
                    for c in ck_list
                )
                if has_sid:
                    log.info("instagram: fast-verified live sessionid cookie without pre-loading homepage")
                    self._ig_ready = True
                    return True
            except Exception:  # noqa: BLE001
                pass
        tab, is_dual = self._get_ig_tab()
        try:
            from .auth import _instagram_logged_in

            tab.goto(self.ig_base + "/", wait_until="domcontentloaded")
            tab.wait_for_timeout(1200)
            if _instagram_logged_in(tab, timeout_sec=15):
                self._ig_ready = True
                self.ig_error = ""
                return True

            for source, mode in self._cookie_sources():
                log.warning("instagram: the session is not valid, importing %s again", source)
                try:
                    from .browser import seed_cookies

                    seed_cookies(self.context, source, mode=mode)
                except Exception as exc:  # noqa: BLE001
                    log.debug("cookie re-import failed: %s", exc)
                    continue
                try:
                    tab.goto(self.ig_base + "/", wait_until="domcontentloaded")
                    tab.wait_for_timeout(1500)
                    if _instagram_logged_in(tab, timeout_sec=20):
                        log.info("instagram: %s brought the session back", source)
                        self._ig_ready = True
                        self.ig_error = ""
                        self.ig_source = source
                        return True
                except Exception as exc:  # noqa: BLE001
                    log.debug("session re-check failed: %s", exc)

            ok = login_instagram(tab, self.ctx, self.notifier, self.state_dir)
            self._ig_ready = bool(ok)
            if not ok:
                self.ig_error = (
                    "the instagram session expired and no credentials are configured"
                )
            return bool(ok)
        except Exception as exc:  # noqa: BLE001
            log.warning("instagram session check failed: %s", exc)
            self.ig_error = str(exc)
            if not is_dual:
                try:
                    tab.wait_for_timeout(600)
                except Exception:  # noqa: BLE001
                    pass
            return False
        finally:
            if is_dual:
                try:
                    self.prs.page.bring_to_front()
                except Exception:  # noqa: BLE001
                    pass
                self._release_ig_tab()

    # ------------------------------------------------------------------ waiting
    def _modal_verdict(self, target: str = "") -> str:
        """Read the verdict straight from the visible task modal or inline div.tk panel."""
        try:
            screen = self.prs.perceive(target)
        except Exception:  # noqa: BLE001
            return ""
        modal = screen.get("modal") or {}
        if modal.get("open") and brain.modal_matches(modal, target):
            v = str(modal.get("verdict") or "")
            if v == "paid":
                return "done"
            if v in ("rejected", "submitted_review", "review"):
                return v
            text = modal.get("text", "") or ""
            if "تم الدفع" in text:
                return "done"
            if "تم الرفض" in text or "مرفوض" in text:
                return "rejected"
            if "تم الإرسال للمراجعة" in text or "تم ارسال للمراجعة" in text:
                return "submitted_review"
            if "قيد المراجعة" in text:
                return "review"
        return ""

    def wait_outcome(self, target: str, timeout_sec: int) -> str:
        """Wait briefly for immediate verdict, moving right on once queued for review."""
        started = time.time()
        deadline = started + timeout_sec
        poll = max(2, int(self.runner.get("verify_poll_sec", 3)))
        grace = min(4, max(0, int(self.runner.get("review_grace_sec", 2))))
        seen = ""
        reviewed_at = 0.0
        missing_state_hits = 0
        while time.time() < deadline:
            screen = self.prs.perceive(target)
            modal = screen.get("modal") or {}
            panel_open = bool(modal.get("open") and brain.modal_matches(modal, target))
            verdict = self._modal_verdict(target) if panel_open else ""
            if verdict in ("done", "rejected"):
                log.info("pr.social: verdict from the task panel: %s", verdict)
                return verdict
            if verdict == "submitted_review":
                log.info("pr.social: task %s submitted for review (قيد المراجعة), moving straight to next task", target)
                return "reviewing"
            if verdict == "review":
                if not reviewed_at:
                    reviewed_at = time.time()
                    log.info("pr.social: task %s submitted for review (modal)", target)
                if time.time() - reviewed_at >= grace:
                    try:
                        state = self.prs.task_state(target, allow_nav=False)
                    except Exception:  # noqa: BLE001
                        state = {}
                    key = str(state.get("status_key") or "")
                    if key == "paid":
                        log.info("pr.social: task %s is now %s", target, state.get("status") or key)
                        return "done"
                    if key == "rejected":
                        log.info("pr.social: task %s is now %s", target, state.get("status") or key)
                        return "rejected"
                    log.info("pr.social: task %s stays under review, moving on", target)
                    return "reviewing"
            if (time.time() - started >= max(3, grace) and panel_open) or not panel_open:
                try:
                    state = self.prs.task_state(target, allow_nav=not panel_open)
                except Exception as exc:  # noqa: BLE001
                    log.debug("task state read failed: %s", exc)
                    state = {}
                key = str(state.get("status_key") or "")
                if key and key != seen:
                    seen = key
                    log.info("pr.social: task %s is now %s", target, state.get("status") or key)
                if key == "paid":
                    return "done"
                if key == "rejected":
                    return "rejected"
                if key == "review":
                    if not reviewed_at:
                        reviewed_at = time.time()
                        log.info("pr.social: task %s is under review, moving on to next task", target)
                    if time.time() - reviewed_at >= grace:
                        return "reviewing"
                if not key:
                    missing_state_hits += 1
                    if missing_state_hits >= 3 and not panel_open:
                        log.warning("pr.social: task %s disappeared from panel and my-tasks, stopping wait", target)
                        break
                else:
                    missing_state_hits = 0
            time.sleep(poll)
        if reviewed_at:
            log.info("pr.social: task %s is still under review", target)
            return "reviewing"
        log.warning("pr.social: verification timeout for %s", target)
        return "timeout"

    # ------------------------------------------------------------------ one task
    def run_one(self, card: dict[str, Any], modal_already_open: bool = False) -> str:
        """Execute a single task. Returns the final status string."""
        started = time.time()
        self._refused = False
        self._last_review_state = None
        target = (card.get("handles") or [""])[0]
        reward = 0.0
        try:
            opened = (
                modal_already_open and (self.prs.card_open() or self.prs._modal_open())
            ) or self.prs.open_card(card)
            if not opened:
                log.warning("the card of the task did not open, skipping it")
                self.ledger.record(
                    "skipped", network="instagram", action="follow+like",
                    target=(card.get("handles") or [""])[0], reward=0.0,
                    detail="the card of the task did not open",
                )
                return "skipped"
            self.prs.page.wait_for_timeout(120 if modal_already_open else 200)
            picked = (card.get("handles") or [""])[0].lstrip("@")

            if (
                not self.prs.card_open()
                and not self.prs._modal_open()
                and not self.prs.has_start_button(card.get("id", ""))
                and not self.prs.has_confirm_button()
            ):
                hold = self.prs.follow_review_hold()
                if hold:
                    log.warning("pr.social: follow verification hold (%s) - pausing to let review finish", hold)
                    self.prs.close_modal()
                    return "follow_review_wait"
                log.warning("the card of %s is not on the screen, skipping the task", picked)
                self.ledger.record(
                    "skipped", network="instagram", action="follow+like", target=picked,
                    reward=0.0, detail="the card of the task did not open",
                )
                self.prs.close_modal()
                return "skipped"

            if not self.prs.has_start_button(card.get("id", "")) and not self.prs.has_confirm_button():
                hold = self.prs.follow_review_hold()
                if hold:
                    log.warning("pr.social: follow verification hold (%s) - pausing to let review finish", hold)
                    self.prs.close_modal()
                    return "follow_review_wait"

            # When "كل الأماكن محجوزة" appears, never sleep and never reload /tasks:
            # press "المهمة التالية" immediately and press "بدء" on the next task continuously.
            max_chain = max(500, int(self.runner.get("max_task_refusals", 0) or 0))
            active_card_id = card.get("id", "")
            steps = {}
            for _attempt in range(max_chain):
                if not self.prs.start_task(target=picked, card_id=active_card_id):
                    log.info("task already started or start button unavailable, checking open panel")
                if self.prs.task_blocked():
                    # Another task is still open in the cabinet; flag cabinet check without sleeping
                    log.warning("the platform holds the task back, another task is still open")
                    self._refused = False
                    self._need_cabinet_check = True
                    self._task_batch = []
                    self.ledger.record(
                        "skipped", network="instagram", action="follow+like", target=picked,
                        reward=0.0, detail="the platform keeps one task at a time",
                        duration_sec=time.time() - started,
                    )
                    self.prs.close_modal()
                    return "skipped"

                # Wait briefly for either task link/verify OR immediate refusal / next-task button
                task_started = False
                deadline = time.time() + 14
                while time.time() < deadline:
                    steps = self.prs.read_steps(active_card_id)
                    if (
                        steps.get("follow_url")
                        or steps.get("post_url")
                        or steps.get("has_ig_link")
                        or steps.get("status") == "busy"
                        or self.prs.has_confirm_button()
                    ):
                        task_started = True
                        break
                    if (
                        self.prs.refusal_message()
                        or self.prs.has_next_button()
                        or self.prs.follow_review_hold()
                        or self.prs.task_blocked()
                    ):
                        break
                    time.sleep(0.2)

                if task_started:
                    if float(steps.get("remaining_n") or -1) == 0:
                        log.warning("task %s shows remaining=0, checking for next task right away", picked)
                        if self.prs.next_task():
                            active_card_id = ""
                            nxt_steps = self.prs.read_steps("")
                            nxt_handle = str(nxt_steps.get("target") or "").lstrip("@")
                            if nxt_handle:
                                picked = nxt_handle
                                target = nxt_handle
                                self._last_target = nxt_handle
                            self._refused = False
                            log.info("trying the next task straight away: %s", picked)
                            continue
                        self.prs.cancel_task()
                        self._refused = False
                        self.ledger.record(
                            "skipped", network="instagram", action="follow+like", target=picked,
                            reward=0.0, detail="no places left for this task",
                            duration_sec=time.time() - started,
                        )
                        self.prs.close_modal()
                        return "skipped"
                    self._refused = False
                    break

                hold = self.prs.follow_review_hold()
                if hold:
                    log.warning("pr.social: follow verification hold (%s) - pausing to let review finish", hold)
                    self._refused = False
                    self.prs.close_modal()
                    return "follow_review_wait"

                if self.prs.limit_state().get("limited"):
                    self._refused = False
                    self.prs.close_modal()
                    return "skipped"

                refusal = self.prs.refusal_message()
                reason = refusal or "the task did not start"
                if not refusal and not self.prs.has_next_button():
                    if brain.recover_with_ai(
                        self.prs.page,
                        picked,
                        goal="start_task_and_reveal_link",
                        sequence=["opened_card:%s" % picked, "clicked_start", "no_link_or_verify_visible"],
                    ):
                        steps = self.prs.read_steps(active_card_id)
                        if steps.get("follow_url") or steps.get("post_url") or steps.get("has_ig_link") or self.prs.has_confirm_button():
                            self._refused = False
                            break

                log.info("task %s refused (%s) -> clicking 'المهمة التالية' immediately", picked, reason)
                if not self.prs.next_task():
                    log.warning("no 'المهمة التالية' button left - staying on tasks without waiting (%s)", picked)
                    self._refused = False
                    self.ledger.record(
                        "skipped", network="instagram", action="follow+like", target=picked,
                        reward=0.0, detail=reason[:200],
                        duration_sec=time.time() - started,
                    )
                    self.prs.close_modal()
                    return "skipped"

                active_card_id = ""
                steps = self.prs.read_steps("")
                next_target = str(steps.get("target") or "").lstrip("@")
                if next_target:
                    picked = next_target
                    target = next_target
                    self._last_target = next_target
                self._refused = False
                log.info("trying the next task straight away: %s", picked)
            else:
                self._refused = False
                self.prs.close_modal()
                return "skipped"
            reward = float(steps.get("reward") or 0.0) or price_of(card.get("price", ""))
            target = steps.get("target") or target
            log.info(
                "task: type=%s target=%s reward=$%s follow=%s post=%s",
                steps.get("type") or "?",
                target,
                reward,
                bool(steps.get("follow_url")),
                bool(steps.get("post_url")),
            )

            if self.runner.get("dry_run"):
                log.info("dry-run: skipping the Instagram actions")
                self.prs.close_modal()
                return "dry_run"

            follow_url = steps.get("follow_url") or ""
            post_url = steps.get("post_url") or ""
            preopened_page = None
            if not follow_url and not post_url:
                # Click truncated task link (↗) and keep the opened Instagram tab alive
                # so follow/like executes straight on it without loading Instagram twice.
                opened = self.prs.open_task_link(self.context, target=target, keep_popup=True)
                follow_url = opened.get("follow_url") or follow_url
                post_url = opened.get("post_url") or post_url
                preopened_page = opened.get("page")
            if not follow_url and not post_url and target:
                follow_url = "%s/%s/" % (self.ig_base, target)

            self.write_status("working", "جاري تنفيذ المهمة @%s على إنستجرام" % (target or "?"))
            action_ok = self._instagram_action(
                steps.get("type", ""),
                follow_url,
                post_url,
                steps.get("text", ""),
                preopened_page=preopened_page,
            )

            if not action_ok:
                issue = ig_last_issue()
                log.warning("task %s: Instagram action not confirmed (%s) - NOT pressing verify, cancelling task", target, issue or "unknown")
                if issue in ("login", "challenge", ""):
                    self._ig_ready = False
                if issue == "unavailable":
                    self.ledger.remember_failure(target, "unavailable profile", hard=True)
                elif issue in ("not_found", "not_confirmed"):
                    self.ledger.remember_failure(target, issue, hard=False)
                self.prs.focus_open_window()
                cancelled = False
                try:
                    cancelled = self.prs.cancel_task()
                except Exception:  # noqa: BLE001
                    cancelled = False
                if not cancelled and not self._on_prsocial_task_ui():
                    try:
                        self.prs.open_my_tasks()
                        self.prs.select_task(target)
                        self.prs.cancel_task()
                    except Exception:  # noqa: BLE001
                        pass
                self.ledger.record(
                    "failed", network="instagram", action="follow+like", target=target,
                    reward=0.0, detail="instagram action failed (%s, verify skipped)" % (issue or "not confirmed"),
                    duration_sec=time.time() - started,
                )
                self.prs.close_modal()
                if "/tasks" not in (self.prs.page.url or "").lower():
                    try:
                        self.prs.open_tasks()
                    except Exception:  # noqa: BLE001
                        pass
                return "rate_limited" if issue == "rate_limited" else "failed"

            self.write_status("working", "تم تنفيذ المتابعة لـ @%s — جاري التحقق على PR.SOCIAL" % (target or "?"))
            seq_trace = [
                "opened_card:%s" % (target or "?"),
                "started:%s" % (steps.get("type") or "follow"),
                "ig_action_ok:%s" % bool(action_ok),
                "return_prsocial_and_verify",
            ]
            confirm_res = self.prs.return_and_confirm(
                target=target, card_id=card.get("id", ""), check_tasks_first=True, sequence=seq_trace
            )
            c_status = confirm_res.get("status", "not_found")
            c_verdict = confirm_res.get("verdict", "")
            if c_status == "already_verdict":
                status = {
                    "paid": "done",
                    "rejected": "rejected",
                    "submitted_review": "reviewing",
                    "review": "reviewing",
                }.get(c_verdict, "reviewing")
                log.info("task %s: platform already shows %s", target, c_verdict or status)
            elif c_status != "confirmed":
                summary = (confirm_res.get("state") or {}).get("summary", "")
                log.warning("task %s: verify button not found (%s)", target, summary)
                self.ledger.remember_failure(target, "verify_not_found: " + summary, hard=False)
                self.ledger.record(
                    "failed", network="instagram", action="follow+like", target=target,
                    reward=0.0, detail=("verify button not found: " + summary)[:300],
                    duration_sec=time.time() - started,
                )
                self.prs.close_modal()
                return "failed"
            elif c_verdict == "submitted_review":
                log.info("pr.social: task %s submitted for review (قيد المراجعة), moving straight to next task", target)
                status = "reviewing"
            elif c_verdict == "paid":
                status = "done"
            elif c_verdict == "rejected":
                status = "rejected"
            else:
                self.prs.page.bring_to_front()
                status = self.wait_outcome(target, int(self.runner.get("verify_timeout_sec", 240)))

            if status == "done":
                self.ledger.remember_success(target)
                self.ledger.record(
                    "completed", network="instagram", action="follow+like", target=target,
                    account="", reward=reward, detail=steps.get("text", "")[:400],
                    duration_sec=time.time() - started, raw={"card": card},
                )
            elif status == "reviewing":
                self.ledger.remember_success(target)
                self.ledger.record(
                    "reviewing", network="instagram", action="follow+like", target=target,
                    account="", reward=reward, detail="submitted, the platform is reviewing it",
                    duration_sec=time.time() - started, raw={"card": card},
                )
            elif status == "broken_link":
                self.ledger.remember_failure(target, "broken_link", hard=True)
                self.prs.report_broken()
                self.ledger.record("failed", network="instagram", action="follow+like", target=target,
                                   reward=0.0, detail="broken link reported",
                                   duration_sec=time.time() - started)
            else:
                self.ledger.remember_failure(target, status, hard=(status == "rejected"))
                self.ledger.record("failed", network="instagram", action="follow+like", target=target,
                                   reward=0.0, detail="verification %s" % status,
                                   duration_sec=time.time() - started)
            if status == "reviewing":
                st_now = self.prs.perceive(target)
                self._last_review_state = st_now
                if st_now.get("next_buttons"):
                    return status
            self.prs.close_modal()
            return status
        except Exception as exc:  # noqa: BLE001
            log.exception("task failed: %s", exc)
            self.ledger.record("failed", network="instagram", action="follow+like", target=target,
                               reward=0.0, detail=str(exc)[:400],
                               duration_sec=time.time() - started)
            try:
                self.prs.close_modal()
            except Exception:  # noqa: BLE001
                pass
            return "error"

    # ------------------------------------------------------------------ resume
    def reconcile_reviews(self, fast_http: bool = True) -> int:
        """Match the tasks the platform reviewed with the ledger.

        pr.social pays a reviewed task later, so the row the bot wrote when
        the task was submitted is updated as soon as the platform shows the
        money (تم الدفع) or rejects it (تم الرفض).
        """
        rows = self.ledger.rows_by_status("reviewing") + self.ledger.rows_by_status("failed")
        rows.sort(key=lambda r: int(r.get("id") or 0))
        try:
            data = self.prs.my_tasks(fast_http=fast_http)
        except Exception as exc:  # noqa: BLE001
            log.debug("could not read the reviewed tasks: %s", exc)
            data = {}
        self._last_mytasks = data or {}
        cards = data.get("cards", [])
        busy = set()
        for card in cards:
            if card.get("status_key") in ("in_progress", "review", "pending"):
                handle = str(card.get("handle") or "").lower().lstrip("@")
                if handle:
                    busy.add(handle)
        self.busy_handles = busy
        by_handle = {}
        for card in cards:
            handle = str(card.get("handle") or "").lower().lstrip("@")
            if handle:
                by_handle[handle] = card
        counters = data.get("counters", {}) or {}
        nothing_open = not int(counters.get("review") or 0) and not int(counters.get("in_progress") or 0)

        changed = 0
        for row in rows:
            handle = str(row.get("target") or "").lower().lstrip("@")
            card = by_handle.get(handle)
            if not card:
                if nothing_open and row.get("status") == "reviewing":
                    # the platform does not know this task any more and
                    # nothing is waiting there
                    self.ledger.update(
                        row["id"], status="lost", reward=0.0,
                        detail="the platform does not list this task any more",
                    )
                    log.info("pr.social: task %s is not on the platform any more", handle)
                    changed += 1
                continue
            key = card.get("status_key")
            if key == "paid":
                reward = float(row.get("reward") or 0) or float(card.get("reward") or 0)
                self.ledger.update(
                    row["id"], status="completed", reward=reward,
                    detail="paid by the platform",
                )
                log.info("pr.social: task %s was paid ($%s)", handle, reward)
                changed += 1
            elif key == "rejected":
                self.ledger.update(
                    row["id"], status="rejected", reward=0.0,
                    detail="rejected by the platform",
                )
                log.info("pr.social: task %s was rejected", handle)
                changed += 1

        # the same task can sit in the ledger twice: the platform pays it
        # once, so only the first row keeps the money
        kept: set[str] = set()
        for row in self.ledger.rows_by_status("completed"):
            handle = str(row.get("target") or "").lower().lstrip("@")
            if not handle:
                continue
            if handle in kept:
                self.ledger.update(
                    row["id"], status="duplicate", reward=0.0,
                    detail="the same task was already counted",
                )
                changed += 1
            else:
                kept.add(handle)
        return changed

    def resume_pending(self) -> int:
        """Finish the tasks a previous run left in progress.

        pr.social allows a single running task at a time, so a task that
        was started but never confirmed blocks every new one.
        """
        try:
            self.prs.open_my_tasks()
            pending = self.prs.pending_tasks()
        except Exception as exc:  # noqa: BLE001
            log.warning("could not read the pending tasks: %s", exc)
            return 0
        if not pending:
            return 0
        handled = 0
        for task in pending:
            target = str(task.get("handle") or "").lstrip("@")
            reward = float(task.get("reward") or 0.0)
            # the cabinet shows one card at a time: select the task first
            self.prs.select_task(target)
            card = {}
            for item in self.prs.my_tasks().get("cards", []):
                if str(item.get("handle") or "").lower().lstrip("@") == target.lower():
                    card = item
                    break
            follow_url = card.get("follow_url") or task.get("follow_url") or ""
            post_url = card.get("post_url") or task.get("post_url") or ""
            # the steps of the task live in the card, not in the row of the
            # history: without them a "follow and like" task would only follow
            step_words = " ".join(
                str(s.get("text") or "") for s in (card.get("steps") or [])
            )
            text = "%s %s %s" % (
                task.get("type") or "",
                card.get("panel_text") or card.get("text") or task.get("text") or "",
                step_words,
            )
            if not follow_url and not post_url and target:
                follow_url = "%s/%s/" % (self.ig_base, target)
            log.info("resume: %s (%s) reward=$%s", target, task.get("status"), reward)
            acted = False
            if task.get("status_key") == "review":
                # the platform is verifying this one already, the action is done
                log.info("resume: %s is under review, waiting for the verdict", target)
            else:
                acted = True
                if not self.ensure_instagram():
                    if not self.runner.get("confirm_without_instagram", False):
                        log.warning("resume: no instagram session, NOT verifying %s until Instagram is restored", target)
                        return handled
                    log.warning("resume: no instagram session, confirming %s on the platform anyway", target)
                    self.prs.confirm_task(handle=target)
                else:
                    action_ok = self._instagram_action(task.get("type", ""), follow_url, post_url, text)
                    if not action_ok:
                        if not self._on_prsocial_task_ui():
                            try:
                                self.prs.open_my_tasks()
                                self.prs.select_task(target)
                            except Exception:  # noqa: BLE001
                                pass
                        log.warning("resume: %s Instagram action not confirmed - NOT pressing verify", target)
                        self._ig_ready = False
                        return handled
                    confirm_res = self.prs.return_and_confirm(target=target, check_tasks_first=True)
                    if confirm_res.get("status") == "not_found":
                        self.ledger.record(
                            "failed", network="instagram", action="resumed", target=target,
                            reward=0.0, detail="resume verify button not found",
                        )
                        handled += 1
                        continue
                    c_verdict = confirm_res.get("verdict", "")
                    if confirm_res.get("status") == "already_verdict" or c_verdict in ("submitted_review", "paid", "rejected"):
                        status = {
                            "paid": "done",
                            "rejected": "rejected",
                            "submitted_review": "reviewing",
                            "review": "reviewing",
                        }.get(c_verdict, "reviewing")
                    else:
                        verify_timeout = int(self.runner.get("verify_timeout_sec", 240))
                        status = self.wait_outcome(target, verify_timeout)
                    verify_timeout = int(self.runner.get("verify_timeout_sec", 240))
                    if status == "done":
                        self.ledger.record(
                            "completed", network="instagram", action="resumed", target=target,
                            reward=reward, detail="resumed task %s" % (task.get("status") or ""),
                        )
                        self.done_targets.add(target.lower())
                        handled += 1
                        continue
                    if status == "reviewing":
                        self.ledger.record(
                            "reviewing", network="instagram", action="resumed", target=target,
                            reward=reward, detail="resumed and queued for review",
                        )
                        handled += 1
                        continue
                    self.ledger.record(
                        "failed", network="instagram", action="resumed", target=target,
                        reward=0.0, detail="resume verification %s" % status,
                    )
                    tries = len([
                        r for r in self.ledger.rows_by_status("failed")
                        if str(r.get("target") or "").lower() == target.lower()
                    ])
                    if tries >= int(self.runner.get("max_stuck_tries", 3)):
                        log.warning("resume: %s is stuck (%d tries), cancelling it", target, tries)
                        try:
                            self.prs.cancel_task()
                        except Exception:  # noqa: BLE001
                            pass
                    handled += 1
                    continue
            verify_timeout = int(self.runner.get("verify_timeout_sec", 240))
            status = self.wait_outcome(target, verify_timeout)
            if status == "done":
                self.ledger.record(
                    "completed", network="instagram", action="resumed", target=target,
                    reward=reward, detail="resumed task %s" % (task.get("status") or ""),
                )
                self.done_targets.add(target.lower())
            elif task.get("status_key") == "review":
                # the platform is reviewing it, the money comes with the verdict
                if acted:
                    self.ledger.record(
                        "reviewing", network="instagram", action="resumed", target=target,
                        reward=0.0, detail="still under review after %ss" % verify_timeout,
                    )
            else:
                self.ledger.record(
                    "failed", network="instagram", action="resumed", target=target,
                    reward=0.0, detail="resume verification %s" % status,
                )
                # a task that stays open blocks every new task of the
                # account, so after a few tries it is cancelled instead of
                # blocking the account for ever
                tries = len([
                    r for r in self.ledger.rows_by_status("failed")
                    if str(r.get("target") or "").lower() == target.lower()
                ])
                if tries >= int(self.runner.get("max_stuck_tries", 3)):
                    log.warning("resume: %s is stuck (%d tries), cancelling it", target, tries)
                    try:
                        self.prs.cancel_task()
                    except Exception:  # noqa: BLE001
                        pass
            handled += 1
        return handled

    @staticmethod
    def _target_of(url: str) -> str:
        import re

        m = re.search(r"instagram\.com/([A-Za-z0-9._]+)", url or "")
        return m.group(1) if m else ""

    def _open_tasks_safe(self) -> bool:
        """Open tasks page, automatically re-logging in if pr.social session expired."""
        try:
            return self.prs.open_tasks()
        except Exception as exc:  # noqa: BLE001
            log.warning("pr.social open_tasks failed (%s) - attempting re-login", exc)
            try:
                from .auth import login_prsocial

                if login_prsocial(self.prs.page, self.ctx, self.notifier, self.state_dir):
                    return self.prs.open_tasks()
            except Exception as exc2:  # noqa: BLE001
                log.warning("pr.social re-login failed: %s", exc2)
            return False

    # ------------------------------------------------------------------ main loop
    def run(self, max_tasks: int = 0, max_duration_min: int = 0, target_balance: float = 0.0) -> dict[str, Any]:
        runner = self.runner
        deadline = time.time() + max_duration_min * 60 if max_duration_min else None
        continuous = (not max_tasks and not max_duration_min and not target_balance)
        done = 0
        errors = 0
        max_errors = int(runner.get("max_consecutive_errors", 3))
        min_reward = float(runner.get("min_reward", 0.0) or 0.0)
        delay_min = float(runner.get("delay_min_sec", 12))
        delay_max = float(runner.get("delay_max_sec", 40))

        self._open_tasks_safe()
        idle_rounds = 0
        self._fast_next_modal = None
        while True:
            if max_tasks and done >= max_tasks:
                self.stop_reason = "reached max tasks (%d)" % max_tasks
                break
            if deadline and time.time() >= deadline:
                self.stop_reason = "reached max duration"
                break
            if target_balance and self.ledger.stats().get("earned", 0) >= target_balance:
                self.stop_reason = "reached target earnings"
                break
            if max_errors > 0 and errors >= max_errors:
                if continuous:
                    log.warning("engine: %d consecutive errors - cooling down 60s and continuing", errors)
                    self._wait_until(
                        60,
                        state="cooling_down",
                        reason="cooling down after %d consecutive errors" % errors,
                        step=10,
                    )
                    errors = 0
                    self._fast_next_modal = None
                    self._task_batch = []
                    self._open_tasks_safe()
                    continue
                self.stop_reason = "too many consecutive errors"
                break

            fast_card = self._fast_next_modal
            self._fast_next_modal = None
            card = None
            modal_open = False
            if fast_card:
                if not self.ensure_instagram():
                    try:
                        self.prs.close_modal()
                    except Exception:  # noqa: BLE001
                        pass
                else:
                    card = fast_card
                    modal_open = True
                    fh = (card.get("handles") or [""])[0]
                    self._remove_from_batch(fh)

            if card is None:
                # 0) If /tasks already displays an active 'مواصلة' task banner, resume it immediately
                cur_prs_url = (self.prs.page.url or "").lower()
                if self.prs.base.lower() in cur_prs_url and "/tasks" in cur_prs_url:
                    st_banner = self.prs.perceive("")
                    cnt_now = st_banner.get("continue_buttons") or []
                    if cnt_now and brain.click_hit(self.prs.page, cnt_now[0].get("hit", "")):
                        self.prs.page.wait_for_timeout(600)
                        c_after = brain.wait_settled(self.prs.page, "", timeout_sec=3.5, require_content=False)
                        c_modal = c_after.get("modal") or {}
                        if c_modal.get("open") and self.ensure_instagram():
                            c_steps = self.prs.read_steps()
                            c_handle = str(c_steps.get("target") or c_modal.get("handle") or "").lstrip("@")
                            c_reward = float(c_steps.get("reward") or 0.0)
                            card = {
                                "id": "",
                                "handles": [c_handle] if c_handle else [""],
                                "price": "$%s" % c_reward,
                                "network": "instagram",
                            }
                            modal_open = True

            if card is None:
                # 1) Reconcile reviewing tasks + inspect cabinet once per cycle (every 12 tasks or after issues)
                cabinet_due = self._need_cabinet_check or (done > 0 and done % 12 == 0)
                used_http_cabinet = False
                if cabinet_due and not self._task_batch:
                    self._last_mytasks = {}
                    try:
                        paid = self.reconcile_reviews(fast_http=True)
                    except Exception as exc:  # noqa: BLE001
                        log.debug("the review reconciliation failed: %s", exc)
                        paid = 0
                    if paid:
                        log.info("engine: %d task(s) were paid by the platform", paid)

                    snap = self._last_mytasks
                    if not snap:
                        try:
                            snap = self.prs.my_tasks(fast_http=True)
                        except Exception as exc:  # noqa: BLE001
                            log.warning("could not read the pending tasks: %s", exc)
                            snap = {}
                    used_http_cabinet = snap.get("_source") == "http"
                    cards_mt = snap.get("cards", []) or []
                    pending = [c for c in cards_mt if c.get("status_key") in ("in_progress", "pending")]
                    open_tasks = len([c for c in cards_mt if c.get("status_key") in ("in_progress", "review", "pending")])
                    self._open_tasks = open_tasks
                    self._need_cabinet_check = False
                else:
                    pending = []
                    open_tasks = self._open_tasks

                if pending:
                    names = ", ".join(str(t.get("handle") or "?") for t in pending[:3])
                    if not self.runner.get("confirm_without_instagram", False) and not self.ensure_instagram():
                        wait = max(30, int(self.runner.get("ig_retry_sec", 60)))
                        log.warning("engine: pending task (%s) waiting for live instagram session before verifying", names)
                        self._wait_until(
                            wait,
                            check=self.ensure_instagram,
                            state="waiting_instagram",
                            reason="بانتظار جلسة إنستجرام لتنفيذ المتابعة قبل الضغط على التحقق (%s)" % names,
                            step=10,
                        )
                        continue
                    log.info("engine: %d task(s) not finished yet (%s) - finishing them first",
                             len(pending), names)
                    self.write_status("finishing", "%d task(s) not finished yet" % len(pending))
                    self.resume_pending()
                    self._need_cabinet_check = True
                    self._wait_until(
                        int(self.runner.get("idle_poll_sec", 60)),
                        check=lambda: self._pending_count() == 0,
                        state="finishing",
                        reason="%d task(s) not finished yet" % len(pending),
                        step=15,
                    )
                    continue

                # 2b) Soft limit check on open tasks
                max_open = int(self.runner.get("max_open_tasks", 10) or 0)
                if max_open and open_tasks >= max_open:
                    log.warning(
                        "engine: %d task(s) are under review (the soft limit is %d) "
                        "- the bot tries the list anyway",
                        open_tasks, max_open,
                    )
                    self.write_status(
                        "working",
                        "%d task(s) under review, the bot keeps trying the list"
                        % open_tasks,
                    )

                # 3) no task can be started without a live instagram session
                if not self.ensure_instagram():
                    wait = max(30, int(self.runner.get("ig_retry_sec", 120)))
                    log.warning("engine: instagram is not available (%s) - waiting %ds",
                                self.ig_error or "no session", wait)
                    reason = self._diagnose(
                        "instagram is not available (%s)" % (self.ig_error or "no session")
                    )
                    if not self._ig_notified:
                        self._ig_notified = True
                        self.notifier.send(
                            "PR.SOCIAL: جلسة انستجرام مش شغالة (%s). البوت هيفضل شغال "
                            "وهيستنى لحد ما تتجدد." % (self.ig_error or "no session")
                        )
                    self._wait_until(
                        wait,
                        check=self.ensure_instagram,
                        state="waiting_instagram",
                        reason=reason,
                        step=10,
                    )
                    continue
                self._ig_notified = False

                # Return to /tasks only if cabinet check navigated away or we aren't on /tasks
                cur_prs_url = (self.prs.page.url or "").lower()
                on_tasks = self.prs.base.lower() in cur_prs_url and "/tasks" in cur_prs_url
                if not on_tasks or (cabinet_due and not used_http_cabinet):
                    if not self._open_tasks_safe():
                        self._wait_until(60, check=self._open_tasks_safe, state="waiting_platform", reason="reconnecting to pr.social", step=15)
                        continue

                # 4) the limit of the hour comes first: the platform shows the
                #    countdown next to the tasks, so the bot has to look for it
                #    before it picks anything
                limit = self.prs.limit_state()
                if limit.get("limited"):
                    minutes = int(limit.get("minutes") or 5)
                    log.warning(
                        "engine: hourly limit reached (%s) - waiting %s minute(s)",
                        limit.get("text") or "الحد الأقصى", minutes,
                    )
                    self.notifier.send(
                        "PR.SOCIAL: وصلنا لحد التنفيذ في الساعة (%s) - البوت هيستنى %s دقيقة."
                        % (limit.get("text") or "حد الساعة", minutes)
                    )
                    self.write_status("waiting_limit", limit.get("text") or "the hourly limit")
                    stop_at = time.time() + min(max(minutes, 1), 90) * 60 + 150

                    def _limit_over() -> bool:
                        try:
                            self.prs.open_tasks()
                        except Exception:  # noqa: BLE001
                            pass
                        return not self.prs.limit_state().get("limited")

                    self._wait_until(
                        max(0.0, stop_at - time.time()),
                        check=_limit_over,
                        state="waiting_limit",
                        reason=limit.get("text") or "the hourly limit",
                        step=20,
                    )
                    log.info("engine: the limit is over, back to the tasks")
                    continue

                st_tasks = self.prs.perceive("")
                cnt_btns = st_tasks.get("continue_buttons") or []
                if cnt_btns:
                    log.info("engine: active 'مواصلة' banner on /tasks (%s) - clicking to resume", cnt_btns[0].get("context", "")[:70])
                    if brain.click_hit(self.prs.page, cnt_btns[0].get("hit", "")):
                        self.prs.page.wait_for_timeout(1200)
                        c_after = brain.wait_settled(self.prs.page, "", timeout_sec=4.0, require_content=False)
                        c_modal = c_after.get("modal") or {}
                        if c_modal.get("open"):
                            c_steps = self.prs.read_steps()
                            c_handle = str(c_steps.get("target") or c_modal.get("handle") or "").lstrip("@")
                            c_reward = float(c_steps.get("reward") or 0.0)
                            card = {
                                "id": "",
                                "handles": [c_handle] if c_handle else [""],
                                "price": "$%s" % c_reward,
                                "network": "instagram",
                            }
                            modal_open = True

                if card is None:
                    # 1) Pop next task straight from the in-memory batch queue (no reload!)
                    card = self._pop_batch_card(min_reward)
                    if card is not None:
                        log.info(
                            "engine: next from batch queue -> @%s (%s, remaining_in_batch=%d)",
                            (card.get("handles") or [""])[0],
                            card.get("price") or "?",
                            len(self._task_batch),
                        )

                if card is None:
                    # 2) Queue empty: fetch a full batch from /tasks (with retry if page loaded empty)
                    batch_size = max(1, int(self.runner.get("batch_size", 20) or 20))
                    fetch_retries = max(1, int(self.runner.get("fetch_retries", 2) or 2))
                    skip_set = self._skip_set()
                    batch_res: dict[str, Any] = {"cards": [], "stats": {"raw": 0, "eligible": 0}}
                    for attempt in range(fetch_retries):
                        if attempt > 0:
                            log.info("engine: batch fetch retry %d/%d after reloading /tasks", attempt + 1, fetch_retries)
                            if not self._open_tasks_safe():
                                break
                        batch_res = self.prs.fetch_task_batch(
                            min_reward=min_reward,
                            networks=self.runner.get("networks"),
                            skip_targets=skip_set,
                            limit=batch_size,
                        )
                        if batch_res.get("cards"):
                            break
                        if int((batch_res.get("stats") or {}).get("raw") or 0) > 0:
                            # Raw cards exist on screen but were filtered out; don't waste retries reloading
                            break
                    fetched = batch_res.get("cards") or []
                    if fetched:
                        self._dumped_empty = False
                        card = fetched[0]
                        self._task_batch = list(fetched[1:])
                        log.info(
                            "engine: queued batch of %d task(s) (starting with @%s %s)",
                            len(fetched),
                            (card.get("handles") or [""])[0],
                            card.get("price") or "?",
                        )

                if card is None:
                    # 1) the account is restricted? wait for the platform
                    note = self.prs.restriction()
                    if note:
                        can_wait = self.runner.get("wait_when_restricted", True)
                        if can_wait and (deadline is None or time.time() < deadline):
                            wait = max(30, int(self.runner.get("restricted_poll_sec", 120)))
                            log.warning("engine: account restricted, waiting %ds for the platform: %s", wait, note)
                            self.notifier.send("PR.SOCIAL: الحساب مقيّد (%s)، البوت بيستنى رفع التقييد." % note)
                            time.sleep(wait)
                            self._open_tasks_safe()
                            continue
                        self.stop_reason = "account restricted: %s" % note
                        log.warning("engine: %s", self.stop_reason)
                        self.write_status("restricted", note)
                        break

                    # 2) Clear diagnostic once per idle streak when 0 eligible tasks were fetched
                    diag = ""
                    try:
                        diag = self.prs.task_cards_diagnostic()
                    except Exception:  # noqa: BLE001
                        diag = ""
                    if not self._dumped_empty:
                        self._dumped_empty = True
                        log.warning("engine: batch fetch found 0 eligible tasks | %s", diag)
                        try:
                            self.prs.dump("tasks_empty")
                        except Exception:  # noqa: BLE001
                            pass

                    # 3) no task right now: keep checking, the list refreshes all
                    #    the time and the bot must not give up on it
                    idle_rounds += 1
                    if self.runner.get("stop_when_no_tasks", False) and idle_rounds >= 5:
                        self.stop_reason = "no tasks left"
                        break
                    poll = float(self.runner.get("idle_poll_sec", 60))
                    ceiling = float(self.runner.get("idle_max_sec", 180))
                    wait = min(ceiling, poll * min(idle_rounds, 4))
                    log.info("no task available (idle round %d) - checking again in %ds", idle_rounds, wait)
                    self._need_cabinet_check = True
                    self._wait_until(
                        wait,
                        check=self._tasks_ready,
                        state="idle",
                        reason="لا توجد مهام متاحة حالياً — يعيد الفحص بالدفعة (%s)" % (diag[:90] if diag else "waiting"),
                        step=20,
                    )
                    continue

            idle_rounds = 0
            self._last_target = str((card.get("handles") or [""])[0])
            try:
                status = self.run_one(card, modal_already_open=modal_open)
            except Exception as exc:  # noqa: BLE001
                # one broken page must not end the window: the task is
                # counted as an error and the bot goes on with the next one
                log.exception("the task %s hit an error: %s", self._last_target, exc)
                status = "error"
            # Save rotated cookies every 4 tasks (and always on failure/end-of-cycle)
            if status in ("error", "failed", "rejected", "rate_limited") or (done % 4 == 0):
                try:
                    from .browser import save_cookies

                    save_cookies(
                        self.context,
                        str(self.ctx.get("browser.cookies_file") or ""),
                    )
                except Exception:  # noqa: BLE001
                    pass
            if status == "follow_review_wait":
                errors = 0
                wait_sec = max(60, int(self.runner.get("follow_review_wait_sec", 300) or 300))
                wait_started = time.time()
                try:
                    before_review = len(self.prs.review_tasks())
                except Exception:  # noqa: BLE001
                    before_review = 0

                def _follow_review_cleared() -> bool:
                    if time.time() - wait_started < 40:
                        return False
                    try:
                        self.reconcile_reviews()
                        if before_review > 0 and len(self.prs.review_tasks()) < before_review:
                            log.info("engine: pending review count dropped, checking if tasks unlocked")
                    except Exception:  # noqa: BLE001
                        pass
                    try:
                        if not self._open_tasks_safe():
                            return False
                        probe = self.prs.pick_card(
                            self.prs.list_cards(), min_reward, self.runner.get("networks"),
                            self.done_targets | self.busy_handles,
                        )
                        if not probe:
                            return False
                        if not self.prs.open_card(probe):
                            return False
                        self.prs.page.wait_for_timeout(800)
                        probe_handle = (probe.get("handles") or [""])[0].lstrip("@")
                        if not self.prs.card_open(probe_handle):
                            self.prs.close_modal()
                            return False
                        unlocked = (
                            self.prs.has_start_button(probe.get("id", ""))
                            or not self.prs.follow_review_hold()
                        )
                        self.prs.close_modal()
                        return unlocked
                    except Exception:  # noqa: BLE001
                        try:
                            self.prs.close_modal()
                        except Exception:  # noqa: BLE001
                            pass
                        return False

                log.info("engine: waiting up to %ds for pr.social to finish checking sent follows", wait_sec)
                self._wait_until(
                    wait_sec,
                    check=_follow_review_cleared,
                    state="waiting_follow_review",
                    reason="جارِ التحقق من المتابعات المرسلة — ينتظر البوت حتى تكتمل المراجعة",
                    step=45,
                )
                log.info("engine: follow review check finished, resuming tasks")
                continue

            if status == "rate_limited":
                errors = 0
                cooldown_sec = max(120, int(self.runner.get("ig_rate_limit_cooldown_sec", 900) or 900))
                log.warning("engine: Instagram rate limit detected, cooling down %ds to protect account", cooldown_sec)
                self.notifier.send(
                    "PR.SOCIAL: إنستجرام طلب الانتظار (تقييد مؤقت). البوت سيستريح %d دقيقة لحماية الحساب."
                    % max(1, round(cooldown_sec / 60))
                )
                self._wait_until(
                    cooldown_sec,
                    state="cooling_down",
                    reason="تقييد مؤقت من إنستجرام — استراحة %d دقيقة لحماية الحساب" % max(1, round(cooldown_sec / 60)),
                    step=30,
                )
                continue

            if status in ("follow_review_wait", "rate_limited"):
                self._task_batch = []
            if status in ("done", "completed", "reviewing"):
                handles = [str(h).lower().lstrip("@") for h in (card.get("handles") or [])]
                if self._last_target:
                    handles.append(self._last_target.lower().lstrip("@"))
                self.done_targets.update(h for h in handles if h)
                for h in handles:
                    self._remove_from_batch(h)
            elif status == "skipped":
                handles = [str(h).lower().lstrip("@") for h in (card.get("handles") or [])]
                if self._last_target:
                    handles.append(self._last_target.lower().lstrip("@"))
                self._mark_temp_skip(handles, cooldown_sec=120.0)
            elif status in ("error", "failed"):
                handles = [str(h).lower().lstrip("@") for h in (card.get("handles") or [])]
                if self._last_target:
                    handles.append(self._last_target.lower().lstrip("@"))
                self._mark_temp_skip(handles, cooldown_sec=300.0)
            self._done = done
            self._errors = errors
            self.write_status(
                "working",
                "last task %s -> %s" % (self._last_target or "-", status),
                last_status=status,
            )
            if self._refused:
                # every campaign of the list was refused: the platform is
                # full right now, so the bot waits instead of hammering it
                self._wait_until(
                    int(self.runner.get("platform_refusal_wait_sec", 120)),
                    state="waiting_platform",
                    reason="the platform refused every task: %s" % (status or ""),
                    step=20,
                )
            if status == "completed" or status == "done":
                done += 1
                errors = 0
            elif status == "reviewing":
                # submitted, the platform pays it later
                done += 1
                errors = 0
            elif status == "dry_run":
                done += 1
            elif status == "skipped":
                errors = 0
            else:
                errors += 1
            if status in ("error", "failed", "rejected"):
                self._need_cabinet_check = True
            self._trim_extra_tabs()
            if done % 3 == 0:
                gc.collect()
            if status == "reviewing":
                will_stop = (
                    (max_tasks and done >= max_tasks)
                    or (deadline and time.time() >= deadline)
                    or (target_balance and self.ledger.stats().get("earned", 0) >= target_balance)
                )
                cached_rev_state = self._last_review_state
                self._last_review_state = None
                if not will_stop and (done % 12 != 0):
                    nxt_res = brain.click_next_task(self.prs.page, pre_state=cached_rev_state)
                    nxt_state = nxt_res.get("state") or {}
                    nxt_modal = nxt_state.get("modal") or {}
                    if nxt_res.get("clicked") and nxt_modal.get("open") and (nxt_modal.get("has_start") or nxt_modal.get("has_verify")):
                        nxt_steps = self.prs.read_steps()
                        nxt_handle = str(nxt_steps.get("target") or nxt_modal.get("handle") or "").lstrip("@")
                        nxt_reward = float(nxt_steps.get("reward") or 0.0)
                        skip_set = self._skip_set()
                        if nxt_handle and nxt_handle.lower() not in skip_set and nxt_reward >= min_reward:
                            self._fast_next_modal = {
                                "id": "",
                                "handles": [nxt_handle],
                                "price": "$%s" % nxt_reward,
                                "network": "instagram",
                            }
                            self._remove_from_batch(nxt_handle)
                            log.info("engine: next task @%s opened via 'المهمة التالية' ($%s)", nxt_handle, nxt_reward)
                        else:
                            self.prs.close_modal()
                    else:
                        self.prs.close_modal()
                else:
                    self.prs.close_modal()
                sleep_jitter(0.15, 0.35)
            elif status == "skipped":
                self.prs.close_modal()
            else:
                self.prs.close_modal()
                sleep_jitter(delay_min, delay_max)

        stats = self.ledger.stats()
        summary = "done=%d failed=%s earned=$%s under_review=$%s (%s)" % (
            done, stats.get("failed"), stats.get("earned"), stats.get("pending"),
            self.stop_reason)
        log.info("run finished: %s", summary)
        self.notifier.summary(stats, self.stop_reason)
        self._done = done
        self._errors = errors
        # a window that ends while the bot is still blocked keeps the reason,
        # so the report says why nothing happened instead of "finished"
        if self.state in ("waiting_instagram", "waiting_platform", "waiting_reviews",
                          "waiting_follow_review", "waiting_limit", "idle"):
            self.write_status(self.state, self.reason or self.stop_reason or "the window ended")
        else:
            self.write_status("finished", self.stop_reason or "the window ended")
        try:
            if self._ig_page is not None and not self._ig_page.is_closed():
                self._ig_page.close()
        except Exception:  # noqa: BLE001
            pass
        self._ig_page = None
        return stats
