"""Driver for the pr.social web app: task list, start, steps, verification."""
from __future__ import annotations

import json
import os
import re
import time
from typing import Any, Optional

from . import brain
from .locators import Spec, click_once, click_safe, dump_dom, find_first, page_text
from .util import get_logger, normalize_space, price_of, sleep_jitter

log = get_logger("prsocial")

PRICE_RE = re.compile(r"\$\s?\d+(?:[.,]\d+)?|\b\d+\.\d{2,}\b")
HANDLE_RE = re.compile(r"@([A-Za-z0-9._]{2,40})")
INSTAGRAM_URL_RE = re.compile(r"https?://(?:www\.)?instagram\.com/[A-Za-z0-9._/-]+", re.I)
POST_URL_RE = re.compile(r"/(?:p|reel|tv|reels)/[A-Za-z0-9_-]+", re.I)

_JS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "js")


def _js(name):
    """Load a DOM helper script from the js/ folder."""
    with open(os.path.join(_JS_DIR, name), "r", encoding="utf-8") as fh:
        return fh.read()


JS_MARK_CARDS = _js("mark_cards.js")
JS_MODAL_INFO = _js("modal_info.js")
JS_BALANCE = _js("balance.js")
JS_MODAL_OPEN = _js("modal_open.js")
JS_MY_TASKS = _js("my_tasks.js")

CONFIRM_BTN_RE = re.compile(
    r"^\s*(التحقق(?:\s+من\s+\S+)*|تحقق(?:\s+من\s+\S+)*|verify(?:\s+my)?(?:\s+\w+)*)\s*$",
    re.I,
)

JS_PANEL_OPEN = """
(handle) => {
  const vis = (el) => !!(el && (el.offsetWidth || el.offsetHeight || el.getClientRects().length));
  const wanted = (handle || '').toLowerCase().replace(/^@/, '');
  if (wanted) {
    const containers = Array.from(document.querySelectorAll('div.tk, .ov-box, [class*="ov-"], [role="dialog"], .modal, [class*="modal"], [class*="sheet"], [class*="drawer"]'));
    const mine = containers.filter(
      (p) => vis(p) && (p.innerText || '').toLowerCase().indexOf('@' + wanted) > -1
    );
    if (!mine.length) return false;
  }
  const steps = Array.from(document.querySelectorAll('.stp, .step, [class*="stp"]')).filter(vis);
  if (steps.length) return true;
  const checks = Array.from(document.querySelectorAll('[data-go="apicheck"], [data-go="cancel"]')).filter(vis);
  if (checks.length) return true;
  const btns = Array.from(document.querySelectorAll('button, [role="button"]')).filter(
    (b) => vis(b) && /^\s*(بدء|ابدأ|إبدأ|start|التحقق|تحقق|verify|إلغاء المهمة)/i.test(b.innerText || '')
  );
  return btns.length > 0;
}
"""

JS_ANCESTOR_TEXT = """
(el) => {
  const out = [];
  let n = el;
  for (let i = 0; i < 8 && n; i++) {
    out.push((n.innerText || '').slice(0, 3000));
    n = n.parentElement;
  }
  return out;
}
"""


class PRSocial:
    def __init__(self, page, ctx, notifier, state_dir: str):
        self.page = page
        self.ctx = ctx
        self.notifier = notifier
        self.state_dir = state_dir
        self.base = str(ctx.get("prsocial.base_url", "https://pr.social")).rstrip("/")
        self.tasks_path = str(ctx.get("prsocial.tasks_path", "/tasks"))
        self._captured_api_cards: list[dict[str, Any]] = []
        self._listener_page = None
        self._ensure_tasks_listener()

    # ---------------- passive API capture (read-only) ----------------
    @staticmethod
    def _normalize_network(raw: str) -> str:
        low = str(raw or "").lower()
        if not low:
            return ""
        if "instagram" in low or any(w in low for w in ("إنستجرام", "انستجرام", "انستغرام", "إنستقرام", "انستقرام", "إنستا", "انستا")):
            return "instagram"
        m = re.search(r"(tiktok|twitter|telegram|youtube|facebook|threads|quora|reddit|likee|bluesky)", low)
        return m.group(1) if m else ""

    @classmethod
    def _normalize_api_card(cls, item: dict[str, Any], idx: int) -> Optional[dict[str, Any]]:
        if not isinstance(item, dict):
            return None
        # Skip items clearly belonging to personal completed/rejected history
        raw_st = str(item.get("status_key") or item.get("status") or item.get("state") or "").lower()
        if any(w in raw_st for w in ("paid", "approved", "completed", "done", "rejected", "cancelled", "canceled", "تم الدفع", "تم الرفض")):
            status = "done"
        elif any(w in raw_st for w in ("verifying", "checking", "جار التحقق")):
            status = "verifying"
        elif any(w in raw_st for w in ("in_progress", "running", "active_user", "قيد التنفيذ")):
            status = "busy"
        else:
            status = "new"

        raw_handle = (
            item.get("handle")
            or item.get("target")
            or item.get("target_username")
            or item.get("username")
            or item.get("account")
            or ""
        )
        handle = str(raw_handle).strip().lstrip("@")
        if not handle:
            for url_key in ("url", "link", "follow_url", "target_url", "profile_url", "post_url"):
                uval = str(item.get(url_key) or "")
                m = re.search(r"instagram\.com/(?:@)?([A-Za-z0-9._]{2,40})", uval, re.I)
                if m and m.group(1).lower() not in ("p", "reel", "tv", "reels", "explore", "stories"):
                    handle = m.group(1)
                    break
        if not handle or len(handle) < 2:
            return None

        title = str(item.get("title") or item.get("type") or item.get("action") or item.get("name") or "").strip()
        net = cls._normalize_network(
            str(item.get("network") or item.get("platform") or item.get("service") or title)
        )
        if not net:
            blob_url = " ".join(str(item.get(k) or "") for k in ("url", "link", "follow_url", "target_url", "post_url"))
            if "instagram.com" in blob_url.lower():
                net = "instagram"
        if not net:
            return None

        raw_price = item.get("price") if item.get("price") is not None else item.get("reward")
        if raw_price is None:
            raw_price = item.get("payout") or item.get("amount") or ""
        if isinstance(raw_price, (int, float)):
            price_str = "$%s" % raw_price
        else:
            price_str = str(raw_price).strip()
            if price_str and not price_str.startswith("$") and re.match(r"^\d", price_str):
                price_str = "$" + price_str

        rem_raw = item.get("remaining")
        if rem_raw is None:
            rem_raw = item.get("slots_left")
        if rem_raw is None:
            rem_raw = item.get("available_slots")
        if rem_raw is None:
            rem_raw = item.get("left")
        try:
            remaining = int(rem_raw) if rem_raw is not None and str(rem_raw).strip() != "" else -1
        except (TypeError, ValueError):
            remaining = -1

        row_id = str(item.get("id") or item.get("task_id") or item.get("campaign_id") or "")
        return {
            "id": "api_%d" % idx,
            "row_id": row_id,
            "price": price_str,
            "handles": [handle],
            "title": title or ("متابعة على Instagram" if net == "instagram" else net),
            "status": status,
            "network": net,
            "remaining": remaining,
            "snippet": (title + " @" + handle + " " + price_str)[:180],
            "_source": "api",
        }

    @classmethod
    def _extract_cards_from_payload(cls, payload: Any) -> list[dict[str, Any]]:
        raw_list = None
        if isinstance(payload, list):
            raw_list = payload
        elif isinstance(payload, dict):
            for key in ("tasks", "cards", "items", "campaigns", "jobs", "available", "data"):
                val = payload.get(key)
                if isinstance(val, list):
                    raw_list = val
                    break
                if isinstance(val, dict):
                    for sub in ("tasks", "cards", "items", "campaigns", "list"):
                        if isinstance(val.get(sub), list):
                            raw_list = val[sub]
                            break
                    if raw_list is not None:
                        break
        if not raw_list:
            return []
        out: list[dict[str, Any]] = []
        for idx, item in enumerate(raw_list[:100]):
            card = cls._normalize_api_card(item, idx)
            if card:
                out.append(card)
        return out

    def _ensure_tasks_listener(self) -> None:
        pg = self.page
        if pg is None or pg is self._listener_page or not hasattr(pg, "on"):
            return
        self._listener_page = pg

        def _on_response(resp) -> None:
            try:
                url = (getattr(resp, "url", "") or "").lower()
                if self.base.lower() not in url:
                    return
                if not any(k in url for k in ("/api/task", "/api/campaign", "/api/job", "/api/available")):
                    return
                if any(bad in url for bad in ("/my-tasks", "/my", "/history", "/verify", "/start", "/cancel", "/apicheck")):
                    return
                if not getattr(resp, "ok", False):
                    return
                headers = getattr(resp, "headers", None) or {}
                ctype = str(headers.get("content-type") or "").lower()
                if "json" not in ctype:
                    return
                payload = resp.json()
                parsed = self._extract_cards_from_payload(payload)
                if not parsed:
                    return
                existing = {
                    str((c.get("handles") or [""])[0]).lower()
                    for c in self._captured_api_cards
                }
                added = 0
                for c in parsed:
                    h = str((c.get("handles") or [""])[0]).lower()
                    if h and h not in existing and len(self._captured_api_cards) < 120:
                        existing.add(h)
                        self._captured_api_cards.append(c)
                        added += 1
                if added:
                    log.info("pr.social: captured %d task(s) from live API response (%s)", added, url.split("?")[0].split(self.base.lower())[-1])
            except Exception:  # noqa: BLE001
                pass

        try:
            pg.on("response", _on_response)
        except Exception:  # noqa: BLE001
            pass

    def _probe_tasks_api(self) -> list[dict[str, Any]]:
        """Best-effort read-only HTTP fetch of task list endpoints when DOM yields 0 cards."""
        req = getattr(getattr(self.page, "context", None), "request", None)
        if req is None:
            return []
        for endpoint in (
            "/api/tasks?platform=instagram",
            "/api/tasks",
            "/api/tasks/available",
            "/api/tasks/list",
            "/api/campaigns",
            "/api/jobs",
        ):
            try:
                resp = req.get(self.base + endpoint, timeout=4500)
                if not getattr(resp, "ok", False):
                    continue
                ctype = str((resp.headers or {}).get("content-type") or "").lower()
                if "json" not in ctype:
                    continue
                parsed = self._extract_cards_from_payload(resp.json())
                if parsed:
                    log.info("pr.social: batch API probe (%s) returned %d task(s)", endpoint, len(parsed))
                    return parsed
            except Exception:  # noqa: BLE001
                continue
        return []

    # ---------------- navigation ----------------
    def _goto_retry(self, url: str) -> None:
        try:
            self.page.goto(url, wait_until="domcontentloaded")
        except Exception as exc:  # noqa: BLE001
            if "interrupted" in str(exc).lower():
                self.page.wait_for_timeout(800)
                self.page.goto(url, wait_until="domcontentloaded")
            else:
                raise

    def focus_open_window(self) -> bool:
        """Anchor self.page to the already-open pr.social window (preferring /tasks) and bring it to front."""
        base_low = self.base.lower()
        try:
            pages = [pg for pg in self.page.context.pages if not pg.is_closed()]
        except Exception:  # noqa: BLE001
            pages = [self.page] if self.page else []
        best = None
        best_score = -1
        for pg in pages:
            try:
                url = (pg.url or "").lower()
            except Exception:  # noqa: BLE001
                continue
            if base_low not in url:
                continue
            if "/login" in url or "/signin" in url:
                score = 1
            elif "/tasks" in url:
                score = 5
            elif "/my-tasks" in url:
                score = 3
            else:
                score = 2
            if pg == self.page:
                score += 1  # tie-break in favor of the existing primary window
            if score > best_score:
                best_score = score
                best = pg
        if best is not None:
            self.page = best
            try:
                self.page.bring_to_front()
            except Exception:  # noqa: BLE001
                pass
            return True
        if self.page:
            try:
                self.page.bring_to_front()
            except Exception:  # noqa: BLE001
                pass
        return False

    def perceive(self, target: str = "") -> dict[str, Any]:
        """Inspect what is currently visible on the pr.social screen."""
        return brain.perceive(self.page, target=target)

    def wait_until_settled(self, target: str = "", timeout_sec: float = 8.0, require_content: bool = False) -> dict[str, Any]:
        """Wait until loading spinners / 'جار التحميل' clear on the current page."""
        return brain.wait_settled(self.page, target=target, timeout_sec=timeout_sec, require_content=require_content)

    def _wait_for_cards_or_empty(self, timeout_sec: float = 10.0) -> int:
        """Wait until task cards render on /tasks (or loading clears with no cards)."""
        deadline = time.time() + max(1.0, float(timeout_sec))
        saw_loading = False
        settled_empty_at = 0.0
        while time.time() < deadline:
            try:
                cards = self.page.evaluate(JS_MARK_CARDS) or []
            except Exception:  # noqa: BLE001
                cards = []
            if cards:
                return len(cards)
            if self._captured_api_cards:
                # Give SPA a brief beat to render the API response it just got
                self.page.wait_for_timeout(350)
                try:
                    cards = self.page.evaluate(JS_MARK_CARDS) or []
                except Exception:  # noqa: BLE001
                    cards = []
                if cards:
                    return len(cards)
            try:
                body = re.sub(r"[\u200e\u200f\u2066-\u2069]", " ", self.page.inner_text("body") or "")
            except Exception:  # noqa: BLE001
                body = ""
            is_loading = bool(re.search(r"(جار[\sٍ]?تحميل المهام|جاري تحميل المهام|جار[\sٍ]?التحميل|جاري التحميل|loading tasks)", body, re.I))
            if is_loading:
                saw_loading = True
                settled_empty_at = 0.0
            elif any(w in body for w in ("لا توجد مهام", "حسابك مقيّد", "الحد الأقصى", "وصلت إلى الحد", "no tasks available")):
                return 0
            else:
                if not settled_empty_at:
                    settled_empty_at = time.time()
                # If we saw loading finish (or waited 3.5s on a settled page), stop waiting
                grace = 1.6 if saw_loading else 3.5
                if time.time() - settled_empty_at >= grace:
                    return 0
            self.page.wait_for_timeout(300)
        return 0

    def open_tasks(self, wait_cards: bool = True, max_scrolls: Optional[int] = None) -> bool:
        self._ensure_tasks_listener()
        self._captured_api_cards = []
        log.info("pr.social: opening tasks page")
        self._goto_retry(self.base + self.tasks_path)
        self.page.wait_for_timeout(650)
        if "/login" in (self.page.url or ""):
            raise RuntimeError("pr.social session expired (redirected to /login)")
        self._select_network_filter()
        if wait_cards:
            found = self._wait_for_cards_or_empty(timeout_sec=11.0)
            if not found:
                # Filter chip may have mounted late on slow CPU — retry filter once
                self._select_network_filter()
                self._wait_for_cards_or_empty(timeout_sec=4.0)
        else:
            self.wait_until_settled(timeout_sec=5.0, require_content=False)
        if max_scrolls is None:
            default_scrolls = int(self.ctx.get("runner.batch_scrolls", 4) or 4)
            rounds = min(default_scrolls, 3) if self.ctx.get("browser.low_memory", True) else default_scrolls
        else:
            rounds = max(0, int(max_scrolls))
        self._scroll_tasks(rounds=rounds)
        try:
            self.page.evaluate("window.scrollTo(0, 0)")
            self.page.wait_for_timeout(200)
        except Exception:  # noqa: BLE001
            pass
        return True

    def _select_network_filter(self) -> None:
        """Click the Instagram filter chip on /tasks (English or Arabic labels)."""
        wanted = [str(n).strip() for n in (self.ctx.get("runner.networks") or ["instagram"]) if n]
        if len(wanted) != 1 or wanted[0].lower() != "instagram":
            return
        try:
            btn = find_first(
                self.page,
                [
                    Spec("css", '[data-platform="instagram"], [data-pl="ig"], [data-p="instagram"]'),
                    Spec("css", 'button[aria-label*="instagram" i], button:has(.ig)'),
                    Spec("css", 'button:has-text("Instagram")'),
                    Spec("role", "button", name=re.compile(r"^\s*(instagram|إنستجرام|انستجرام|انستغرام|إنستقرام|انستقرام)(\s*[\d,]+)?\s*$", re.I)),
                ],
                timeout_ms=2500,
            )
            if btn is not None and click_safe(btn, timeout_ms=3000):
                sleep_jitter(0.25, 0.5)
                for _ in range(10):
                    try:
                        txt = self.page.inner_text("body") or ""
                        if "جار تحميل المهام" not in txt and "جاري تحميل المهام" not in txt:
                            break
                    except Exception:  # noqa: BLE001
                        break
                    self.page.wait_for_timeout(280)
                log.info("pr.social: selected Instagram filter tab")
        except Exception:  # noqa: BLE001
            pass

    def _scroll_tasks(self, rounds: int = 3) -> None:
        """Scroll the task list across multiple rounds, stopping early when count stops growing."""
        prev_count = -1
        stagnant = 0
        for _ in range(max(0, int(rounds))):
            try:
                cur_count = len(self.page.evaluate(JS_MARK_CARDS) or [])
                if cur_count == prev_count and cur_count >= 0:
                    stagnant += 1
                    if stagnant >= 1 and cur_count > 0:
                        break
                    if stagnant >= 2:
                        break
                else:
                    stagnant = 0
                prev_count = cur_count
                self.page.evaluate("window.scrollBy(0, Math.max(700, window.innerHeight || 800))")
                sleep_jitter(0.3, 0.55)
            except Exception as exc:  # noqa: BLE001
                log.debug("the scroll of the task list failed: %s", exc)
                return

    # ---------------- task discovery (single + batch) ----------------
    def list_cards(self) -> list[dict[str, Any]]:
        try:
            cards = self.page.evaluate(JS_MARK_CARDS) or []
        except Exception as exc:  # noqa: BLE001
            log.debug("list_cards evaluate failed: %s", exc)
            cards = []
        log.info("pr.social: %d task cards on screen", len(cards))
        return cards

    def _filter_and_sort_cards(
        self,
        cards: list[dict[str, Any]],
        min_reward: float = 0.0,
        networks: Optional[list[str]] = None,
        skip_targets: Optional[set] = None,
    ) -> tuple[list[dict[str, Any]], dict[str, int]]:
        wanted = [str(n).lower() for n in (networks or ["instagram"])]
        skip = {str(s).lower().lstrip("@") for s in (skip_targets or set()) if s}
        stats = {
            "raw": len(cards),
            "eligible": 0,
            "skipped_status": 0,
            "skipped_network": 0,
            "skipped_reward": 0,
            "skipped_booked": 0,
            "skipped_handle": 0,
            "skipped_skipset": 0,
        }
        eligible: list[tuple[float, int, int, dict[str, Any]]] = []
        seen_handles: set[str] = set()
        for idx, card in enumerate(cards):
            if card.get("status") in ("done", "busy", "verifying"):
                stats["skipped_status"] += 1
                continue
            network = self._normalize_network(card.get("network") or "") or (card.get("network") or "").lower()
            if not network or not any(w in network for w in wanted):
                stats["skipped_network"] += 1
                continue
            reward = price_of(card.get("price", ""))
            if reward <= 0 or reward < min_reward:
                stats["skipped_reward"] += 1
                continue
            remaining = card.get("remaining", -1)
            try:
                remaining = int(remaining)
            except (TypeError, ValueError):
                remaining = -1
            if remaining == 0:
                stats["skipped_booked"] += 1
                continue
            handles = [str(h).lower().lstrip("@") for h in (card.get("handles") or []) if h]
            if not handles:
                stats["skipped_handle"] += 1
                continue
            if skip and all(h in skip for h in handles):
                stats["skipped_skipset"] += 1
                continue
            primary = handles[0]
            if primary in seen_handles:
                continue
            seen_handles.add(primary)
            blob = (str(card.get("title") or "") + " " + str(card.get("snippet") or "") + " " + str(card.get("text") or "")).lower()
            is_single_follow = 0 if any(w in blob for w in ("إعجاب", "لايك", "like", "منشور")) else 1
            eligible.append((reward, is_single_follow, -idx, card))
        eligible.sort(key=lambda item: (item[0], item[1], item[2]), reverse=True)
        stats["eligible"] = len(eligible)
        return [item[3] for item in eligible], stats

    def pick_card(self, cards: list[dict[str, Any]], min_reward: float = 0.0,
                  networks: Optional[list[str]] = None,
                  skip_targets: Optional[set] = None) -> Optional[dict[str, Any]]:
        eligible, _stats = self._filter_and_sort_cards(cards, min_reward, networks, skip_targets)
        return eligible[0] if eligible else None

    def fetch_task_batch(
        self,
        min_reward: float = 0.0,
        networks: Optional[list[str]] = None,
        skip_targets: Optional[set] = None,
        limit: int = 20,
        max_scrolls: Optional[int] = None,
        probe_api: bool = True,
    ) -> dict[str, Any]:
        """Collect a full batch of eligible task cards across DOM scrolls and captured/probed JSON APIs."""
        self._ensure_tasks_listener()
        merged: list[dict[str, Any]] = []
        seen_handles: set[str] = set()
        dom_total = 0
        api_total = 0

        def _merge(items: list[dict[str, Any]], src: str) -> int:
            nonlocal dom_total, api_total
            added = 0
            for item in items:
                handles = [str(h).lower().lstrip("@") for h in (item.get("handles") or []) if h]
                key = handles[0] if handles else ""
                if not key or key in seen_handles:
                    continue
                seen_handles.add(key)
                if not item.get("_source"):
                    item = dict(item, _source=src)
                merged.append(item)
                if src == "dom":
                    dom_total += 1
                else:
                    api_total += 1
                added += 1
            return added

        # Pass 1: current DOM snapshot
        _merge(self.list_cards(), "dom")

        # Pass 2: scroll across multiple rounds to pull the entire batch rendered lazily
        if max_scrolls is None:
            default_scrolls = int(self.ctx.get("runner.batch_scrolls", 4) or 4)
            scroll_rounds = min(default_scrolls, 3) if self.ctx.get("browser.low_memory", True) else default_scrolls
        else:
            scroll_rounds = max(0, int(max_scrolls))
        stagnant = 0
        for _ in range(scroll_rounds):
            if len(merged) >= max(limit * 2, 40):
                break
            try:
                self.page.evaluate("window.scrollBy(0, Math.max(700, window.innerHeight || 800))")
                sleep_jitter(0.28, 0.5)
                round_cards = self.page.evaluate(JS_MARK_CARDS) or []
            except Exception as exc:  # noqa: BLE001
                log.debug("batch scroll failed: %s", exc)
                break
            added = _merge(round_cards, "dom")
            if added == 0:
                stagnant += 1
                if stagnant >= 2 or (merged and stagnant >= 1):
                    break
            else:
                stagnant = 0
        if scroll_rounds > 0:
            try:
                self.page.evaluate("window.scrollTo(0, 0)")
                self.page.wait_for_timeout(150)
            except Exception:  # noqa: BLE001
                pass

        # Pass 3: merge passively captured API task cards
        if self._captured_api_cards:
            _merge(self._captured_api_cards, "api")

        # Pass 4: read-only API probe when DOM + passive capture returned nothing
        if not merged and probe_api:
            probed = self._probe_tasks_api()
            if probed:
                _merge(probed, "api")

        eligible, stats = self._filter_and_sort_cards(merged, min_reward, networks, skip_targets)
        batch = eligible[: max(1, int(limit or 20))]
        source = "merged" if (dom_total and api_total) else ("api" if api_total else "dom")
        log.info(
            "pr.social: batch fetched source=%s raw=%d (dom=%d api=%d) eligible=%d queued=%d "
            "[skip: status=%d net=%d reward=%d booked=%d seen=%d]",
            source,
            stats["raw"],
            dom_total,
            api_total,
            stats["eligible"],
            len(batch),
            stats["skipped_status"],
            stats["skipped_network"],
            stats["skipped_reward"],
            stats["skipped_booked"],
            stats["skipped_skipset"],
        )
        return {"cards": batch, "stats": stats, "source": source, "raw_cards": merged}

    def task_cards_diagnostic(self) -> str:
        """Compact one-line diagnostic of /tasks when no eligible card is found."""
        try:
            url = str(self.page.url or "")
        except Exception:  # noqa: BLE001
            url = "?"
        try:
            raw_body = re.sub(r"[\u200e\u200f\u2066-\u2069]", " ", self.page.inner_text("body") or "")
            snippet = normalize_space(raw_body)[:180]
        except Exception:  # noqa: BLE001
            snippet = ""
        alerts = []
        for label, rx in (
            ("empty_notice", r"لا توجد مهام|no tasks"),
            ("restricted", r"حسابك مقيّد"),
            ("hourly_limit", r"الحد الأقصى|وصلت إلى الحد|تجاوزت الحد"),
            ("follow_hold", r"جار[يٍ]?\s*التحقق\s*من\s*متابعاتك"),
            ("other_running", r"مهمة أخرى قيد التنفيذ"),
            ("loading", r"جار[\sٍ]?تحميل المهام|جاري تحميل المهام"),
        ):
            if re.search(rx, snippet, re.I):
                alerts.append(label)
        return "url=%s alerts=%s api_captured=%d body='%s'" % (
            url,
            ",".join(alerts) if alerts else "none",
            len(self._captured_api_cards),
            snippet[:120],
        )

    def card_open(self, handle: str = "") -> bool:
        """True when the card of the task is really open.

        The list rows carry only the title, the price and the account; the
        steps, the link and the confirm button show up in the card that
        opens.  So the panel tells us whether the task was really opened -
        and with the account of the task it also tells us whether the open
        card is the right one.
        """
        try:
            return bool(self.page.evaluate(JS_PANEL_OPEN, handle or ""))
        except Exception as exc:  # noqa: BLE001
            log.debug("panel check failed: %s", exc)
            return False

    def _locate_card_by_handle(self, handle: str, row_id: str = "") -> list[Any]:
        """Re-locate a queued batch card live on /tasks when data-prbot-card went stale."""
        clean = (handle or "").strip().lower().lstrip("@")
        out: list[Any] = []
        if row_id:
            try:
                loc = self.page.locator("[data-id='%s'], [data-task-id='%s']" % (row_id, row_id)).first
                if loc.count():
                    out.append(loc)
            except Exception:  # noqa: BLE001
                pass
        if clean:
            try:
                loc = self.page.locator("[data-prbot-handle='%s']" % clean).first
                if loc.count():
                    out.append(loc)
            except Exception:  # noqa: BLE001
                pass
            if not out:
                # Re-run marker script to tag newly rendered / scrolled cards
                try:
                    self.page.evaluate(JS_MARK_CARDS)
                    loc = self.page.locator("[data-prbot-handle='%s']" % clean).first
                    if loc.count():
                        out.append(loc)
                except Exception:  # noqa: BLE001
                    pass
            if not out:
                try:
                    # Fallback text lookup inside visible task cards or rows
                    for sel in (".tk-item", ".tcard", "[data-action='open']", "button.trow"):
                        cand = self.page.locator(sel).filter(has_text=re.compile(re.escape(clean), re.I)).first
                        if cand.count():
                            out.append(cand)
                            break
                except Exception:  # noqa: BLE001
                    pass
        return out

    def open_card(self, card: dict[str, Any]) -> bool:
        """Open the card of a task (works for fresh DOM cards and queued batch cards)."""
        card_id = str(card.get("id") or "")
        handle = str((card.get("handles") or [""])[0] or "").lstrip("@")
        row_id = str(card.get("row_id") or "")
        is_api_card = str(card.get("_source") or "") == "api" or card_id.startswith("api_")
        candidates: list[Any] = []

        if card_id and not is_api_card:
            try:
                t_loc = self.page.locator("[data-prbot-card-title='%s']" % card_id).first
                c_loc = self.page.locator("[data-prbot-card='%s']" % card_id).first
                # Verify cached data-prbot-card still matches this batch handle
                matches_handle = True
                if handle and c_loc.count():
                    tagged_h = (c_loc.get_attribute("data-prbot-handle") or "").lower()
                    if tagged_h and tagged_h != handle.lower():
                        matches_handle = False
                if matches_handle:
                    if t_loc.count():
                        candidates.append(t_loc)
                    if c_loc.count():
                        candidates.append(c_loc)
            except Exception:  # noqa: BLE001
                pass

        # If stale or sourced from API batch, locate live by handle / row_id
        if not candidates:
            candidates = self._locate_card_by_handle(handle, row_id)
        if not candidates and handle:
            # Scroll briefly to bring a batch card further down the list into view
            for _ in range(3):
                try:
                    self.page.evaluate("window.scrollBy(0, Math.max(700, window.innerHeight || 800))")
                    self.page.wait_for_timeout(250)
                except Exception:  # noqa: BLE001
                    break
                candidates = self._locate_card_by_handle(handle, row_id)
                if candidates:
                    break

        if not candidates:
            price = card.get("price") or ""
            if price and not handle:
                alt = find_first(self.page, [Spec("text", price)], timeout_ms=4000)
                if alt is not None and click_safe(alt):
                    sleep_jitter(0.5, 0.9)
                    return self.card_open()
            return False

        for target in candidates:
            try:
                target.scroll_into_view_if_needed(timeout=4000)
            except Exception:  # noqa: BLE001
                pass
            if click_safe(target, timeout_ms=6000):
                sleep_jitter(0.25, 0.5)
                if self.card_open():
                    return True
        # Final fallback: trigger DOM click directly on the container
        for target in candidates[-1:]:
            try:
                target.evaluate("el => el.click()")
                sleep_jitter(0.35, 0.65)
            except Exception:  # noqa: BLE001
                pass
        return self.card_open()

    def _task_buttons(self, card_id: str = "") -> list[Any]:
        """The buttons of the card we opened (or every button on the page)."""
        out: list[Any] = []
        if card_id:
            try:
                scope = self.page.locator("[data-prbot-card='%s']" % card_id)
                if scope.count():
                    out = scope.locator("button, a[role=button]").all()
            except Exception:  # noqa: BLE001
                out = []
        if not out:
            try:
                out = self.page.locator("button, a[role=button]").all()[:120]
            except Exception:  # noqa: BLE001
                out = []
        return out

    def _button_belongs_to(self, btn, target: str) -> bool:
        """True when the button sits inside the card of that account."""
        wanted = (target or "").lower().lstrip("@")
        if not wanted:
            return True
        try:
            texts = btn.evaluate(JS_ANCESTOR_TEXT) or []
        except Exception:  # noqa: BLE001
            return True
        for text in texts:
            if wanted in (text or "").lower().replace("@", ""):
                return True
        return False

    # ---------------- task lifecycle ----------------
    def modal_info(self, card_id: str = "") -> dict[str, Any]:
        info = self.page.evaluate(JS_MODAL_INFO, card_id or "") or {}
        return info

    def start_task(self, target: str = "", card_id: str = "") -> bool:
        """Press the 'start' button of the card we picked.

        If the task is already started (verify button or 'قيد التنفيذ' is
        visible), returns True without wasting time looking for 'بدء'.
        """
        sleep_jitter(0.05, 0.12)
        if self.has_confirm_button():
            log.info("pr.social: verify button already visible, task already started")
            return True
        info = self.modal_info(card_id)
        if re.search(r"(قيد التنفيذ|جاري التنفيذ|in progress|started)", info.get("text", ""), re.I) and not self.has_start_button(card_id):
            log.info("pr.social: task already in progress")
            return True
        candidates = []
        search_pool = []
        try:
            panel_loc = self.page.locator(".ov-box, [class*='ov-'], [role='dialog'], div.tk, .modal, [class*='modal'], [class*='sheet'], [class*='drawer']")
            if panel_loc.count():
                search_pool = [b for b in panel_loc.locator("button, a[role=button]").all()[:60] if b.is_visible()]
        except Exception:  # noqa: BLE001
            search_pool = []
        if not search_pool:
            search_pool = self._task_buttons("")
        for btn in search_pool:
            try:
                if not btn.is_visible():
                    continue
                label = (btn.inner_text() or "").strip()
            except Exception:  # noqa: BLE001
                continue
            if not re.search(r"(بدء|ابدأ|إبدأ|start)", label, re.I):
                continue
            if not (PRICE_RE.search(label) or len(label) < 28):
                continue
            candidates.append(btn)

        clicked = False
        for btn in candidates:
            if target and not self._button_belongs_to(btn, target):
                continue
            if click_safe(btn):
                clicked = True
                break
        if not clicked and candidates:
            log.warning("pr.social: start button not inside the card of %s", target)
            if click_safe(candidates[0]):
                clicked = True
        if not clicked:
            btn = find_first(
                self.page,
                [Spec("role", "button", name=re.compile(r"^\s*(بدء|ابدأ|إبدأ|start)", re.I))],
                timeout_ms=5000,
            )
            clicked = click_safe(btn) if btn is not None else False
        if not clicked:
            info = self.modal_info()
            text = info.get("text", "")
            if re.search(r"(قيد التنفيذ|جاري التنفيذ|in progress|started)", text, re.I):
                log.info("pr.social: task already in progress")
                return True
        if clicked:
            body = ""
            try:
                body = re.sub(r"[\u200e\u200f\u2066-\u2069]", " ", self.page.inner_text("body") or "")
            except Exception:  # noqa: BLE001
                body = ""
            if "مهمة أخرى قيد التنفيذ" in body or "مهمة اخري قيد التنفيذ" in body:
                log.warning("pr.social: the platform says another task is still running")
        log.info("pr.social: start button %s", "clicked" if clicked else "NOT found")
        if clicked:
            self.page.wait_for_timeout(150)
        return clicked

    def read_steps(self, card_id: str = "") -> dict[str, Any]:
        """Extract target handle, follow URL and post URL from the open task."""
        info = self.modal_info(card_id)
        links = info.get("links", [])
        post_candidates = []
        profile_candidates = []
        for link in links:
            href = (link.get("href") or "").strip()
            text = (link.get("text") or "").strip()
            probe = "%s %s" % (href, text)
            if not href or href == "#":
                if re.match(r"https?://", text):
                    href = text.split()[0]
                    probe = href
                else:
                    continue
            if POST_URL_RE.search(probe):
                post_candidates.append(href)
            else:
                profile_candidates.append(href)
        post_url = post_candidates[0] if post_candidates else ""
        follow_url = profile_candidates[0] if profile_candidates else ""
        if not follow_url and post_url and not POST_URL_RE.search(post_url):
            follow_url = post_url
        handles = info.get("handles", [])
        target = info.get("target") or (handles[0] if handles else "")
        if not target and follow_url:
            m = re.search(r"instagram\.com/([A-Za-z0-9._]+)", follow_url)
            if m:
                target = m.group(1)
        def _num(value):
            try:
                return float(str(value).replace(",", "").strip())
            except (TypeError, ValueError):
                return -1.0

        return {
            "reward": price_of(info.get("reward", "")),
            "target": target,
            "type": info.get("title", ""),
            "follow_url": follow_url,
            "post_url": post_url,
            "text": info.get("text", ""),
            "status": info.get("status", "new"),
            "steps": info.get("steps", []),
            "followers": info.get("followers", ""),
            "remaining": info.get("remaining", ""),
            "followers_n": _num(info.get("followers", "")),
            "remaining_n": _num(info.get("remaining", "")),
            "has_ig_link": bool(info.get("has_ig_link")),
            "links": links,
        }

    def open_task_link(self, context, target: str = "", keep_popup: bool = False) -> dict[str, Any]:
        """Click the task link box / arrow (↗) inside the open panel to capture the real URL.

        When keep_popup=True and clicking opens a new Instagram tab, the live tab is
        returned under 'page' so the caller can perform the follow/like directly without
        closing it and reloading the exact same Instagram page a second time.
        """
        out: dict[str, Any] = {"follow_url": "", "post_url": "", "page": None}
        panel = ".ov-box, [class*='ov-'], [role='dialog'], div.tk, .modal, [class*='modal'], [class*='sheet'], [class*='drawer']"
        selectors = [
            f":is({panel}) :is(.lrow, .stp) a",
            f":is({panel}) :is(.lrow, .stp) button",
            f":is({panel}) .stp :is(a, button, [role='button'])",
            f":is({panel}) :is(a, button, [role='button']):has-text('instagram.c')",
            ":is(.lrow, .stp) :is(a, button, [role='button'])",
            ":is(a, button, [role='button']):has-text('instagram.c')",
        ]
        candidates = []
        seen_boxes = set()
        for sel in selectors:
            try:
                loc = self.page.locator(sel)
                cnt = min(loc.count(), 12)
                for idx in range(cnt):
                    el = loc.nth(idx)
                    if not el.is_visible():
                        continue
                    txt = (el.inner_text() or "").strip()
                    aria = (el.get_attribute("aria-label") or "").strip()
                    title = (el.get_attribute("title") or "").strip()
                    dgo = (el.get_attribute("data-go") or "").strip()
                    cls = (el.get_attribute("class") or "").strip()
                    href_attr = (el.get_attribute("href") or el.get_attribute("data-href") or el.get_attribute("data-url") or el.get_attribute("data-link") or "").strip()
                    target_attr = (el.get_attribute("target") or "").strip()
                    if re.search(r"(copy|نسخ|إلغاء|cancel|لا يعمل|report|التحقق|verify|بدء|start)", f"{txt} {aria} {title} {dgo} {cls}", re.I):
                        continue
                    # Fast path: attribute already holds full Instagram URL
                    if href_attr and "instagram.com/" in href_attr.lower() and "..." not in href_attr and "…" not in href_attr:
                        if POST_URL_RE.search(href_attr):
                            out["post_url"] = href_attr
                        else:
                            out["follow_url"] = href_attr
                        return out
                    is_anchor = bool(href_attr or target_attr == "_blank")
                    if not is_anchor and not txt and not re.search(r"(open|link|external|visit|go|فتح|رابط)", f"{aria} {title} {dgo} {cls}", re.I):
                        continue
                    try:
                        box = el.bounding_box()
                        key = (round(box["x"]), round(box["y"])) if box else None
                    except Exception:  # noqa: BLE001
                        key = None
                    if key is not None:
                        if key in seen_boxes:
                            continue
                        seen_boxes.add(key)
                    candidates.append(el)
            except Exception:  # noqa: BLE001
                continue

        for candidate in candidates[:3]:
            before_pages = list(context.pages)
            before_url = self.page.url
            opened_url = ""
            popup = None
            keep_this_popup = False
            try:
                with context.expect_page(timeout=4000) as page_info:
                    click_safe(candidate, timeout_ms=4000)
                popup = page_info.value
                # Wait only until the popup resolves past about:blank / pr.social redirect
                url_deadline = time.time() + 6.0
                while time.time() < url_deadline:
                    try:
                        cur_u = popup.url or ""
                    except Exception:  # noqa: BLE001
                        break
                    if cur_u and cur_u != "about:blank" and "pr.social" not in cur_u.lower():
                        opened_url = cur_u
                        break
                    self.page.wait_for_timeout(150)
                if not opened_url:
                    try:
                        popup.wait_for_load_state("domcontentloaded", timeout=4000)
                        opened_url = popup.url or ""
                    except Exception:  # noqa: BLE001
                        pass
            except Exception:  # noqa: BLE001
                self.page.wait_for_timeout(450)
                after_pages = [pg for pg in context.pages if pg not in before_pages]
                if after_pages:
                    popup = after_pages[-1]
                    try:
                        opened_url = popup.url or ""
                    except Exception:  # noqa: BLE001
                        opened_url = ""
                elif self.page.url != before_url:
                    opened_url = self.page.url or ""
                    try:
                        self.page.go_back(wait_until="domcontentloaded")
                    except Exception:  # noqa: BLE001
                        pass

            if opened_url and "pr.social" not in opened_url.lower():
                log.info("pr.social: opened task link -> %s", opened_url)
                if POST_URL_RE.search(opened_url):
                    out["post_url"] = opened_url
                else:
                    out["follow_url"] = opened_url
                if keep_popup and popup is not None and popup != self.page:
                    try:
                        if not popup.is_closed():
                            out["page"] = popup
                            keep_this_popup = True
                    except Exception:  # noqa: BLE001
                        pass
                if not keep_this_popup and popup is not None and popup != self.page:
                    try:
                        popup.close()
                    except Exception:  # noqa: BLE001
                        pass
                return out

            if popup is not None and popup != self.page:
                try:
                    popup.close()
                except Exception:  # noqa: BLE001
                    pass
        return out

    # ---------------- my-tasks (history + the task left in progress) ----------------
    def open_my_tasks(self) -> bool:
        """Open the cabinet page that lists every task of the account."""
        log.info("pr.social: opening my-tasks page")
        self._goto_retry(self.base + "/my-tasks")
        self.page.wait_for_timeout(600)
        if "/login" in self.page.url:
            raise RuntimeError("pr.social session expired (redirected to /login)")
        self.wait_until_settled(timeout_sec=5.0, require_content=True)
        return True

    def my_tasks_fast(self) -> Optional[dict[str, Any]]:
        """Try reading the user's cabinet via context HTTP cookies without navigating the browser away from /tasks."""
        req = getattr(self.page.context, "request", None)
        if req is None:
            return None
        for endpoint in ("/api/my-tasks", "/api/tasks/my", "/api/user/tasks"):
            try:
                resp = req.get(self.base + endpoint, timeout=4000)
                if not resp.ok:
                    continue
                ctype = (resp.headers.get("content-type") or "").lower()
                if "json" not in ctype:
                    continue
                payload = resp.json()
                raw_list = None
                if isinstance(payload, list):
                    raw_list = payload
                elif isinstance(payload, dict):
                    for key in ("cards", "tasks", "items", "data"):
                        if isinstance(payload.get(key), list):
                            raw_list = payload[key]
                            break
                if raw_list is None:
                    continue
                cards = []
                counters = {"total": len(raw_list), "in_progress": 0, "review": 0, "paid": 0}
                for item in raw_list:
                    if not isinstance(item, dict):
                        continue
                    handle = str(item.get("handle") or item.get("target") or item.get("target_username") or item.get("username") or "").lstrip("@")
                    raw_st = str(item.get("status_key") or item.get("status") or "").lower()
                    if any(w in raw_st for w in ("paid", "approved", "completed", "done", "تم الدفع")):
                        sk = "paid"
                        counters["paid"] += 1
                    elif any(w in raw_st for w in ("reject", "رفض")):
                        sk = "rejected"
                    elif any(w in raw_st for w in ("review", "pending_review", "مراجع")):
                        sk = "review"
                        counters["review"] += 1
                    elif any(w in raw_st for w in ("progress", "pending", "active", "قيد التنفيذ")):
                        sk = "in_progress"
                        counters["in_progress"] += 1
                    else:
                        sk = raw_st or "unknown"
                    cards.append({
                        "handle": handle,
                        "status_key": sk,
                        "status": str(item.get("status") or sk),
                        "reward": float(item.get("reward") or item.get("price") or 0.0),
                        "type": str(item.get("type") or item.get("title") or ""),
                        "follow_url": str(item.get("follow_url") or item.get("url") or ""),
                        "post_url": str(item.get("post_url") or ""),
                    })
                log.info("pr.social: fast HTTP cabinet read (%s -> %d items)", endpoint, len(cards))
                return {"cards": cards, "counters": counters, "_source": "http"}
            except Exception:  # noqa: BLE001
                continue
        return None

    def my_tasks(self, fast_http: bool = False) -> dict[str, Any]:
        """Structured snapshot of the task cards shown on /my-tasks (via HTTP first when fast_http=True)."""
        if fast_http:
            fast = self.my_tasks_fast()
            if fast is not None:
                return fast
        try:
            if "/my-tasks" not in self.page.url:
                self.open_my_tasks()
            res = self.page.evaluate(JS_MY_TASKS) or {}
            res["_source"] = "dom"
            return res
        except Exception as exc:  # noqa: BLE001
            log.debug("my-tasks parse failed: %s", exc)
            return {}

    def pending_tasks(self) -> list[dict[str, Any]]:
        """Tasks that block the next task.

        pr.social allows one *running* task at a time.  A task that is
        under review does not block a new one: it was submitted already and
        the platform pays it later, so it is tracked separately.
        """
        data = self.my_tasks()
        return [c for c in data.get("cards", []) if c.get("status_key") in ("in_progress", "pending")]

    def review_tasks(self) -> list[dict[str, Any]]:
        """Tasks the platform is reviewing (submitted, not paid yet)."""
        data = self.my_tasks()
        return [c for c in data.get("cards", []) if c.get("status_key") == "review"]

    def open_task_count(self) -> int:
        """How many tasks of the account are still open.

        A task is open while it is running or under review.  The platform
        refuses new tasks once too many of them are open, so the bot has to
        know the number.
        """
        data = self.my_tasks()
        cards = data.get("cards", [])
        return len([c for c in cards
                    if c.get("status_key") in ("in_progress", "review", "pending")])

    def task_state(self, target: str, allow_nav: bool = True) -> dict[str, Any]:
        """Live state of one task: reads HTTP cabinet first so the open /tasks window is not disturbed."""
        wanted = (target or "").lower().lstrip("@")
        fast = self.my_tasks_fast()
        if fast is not None:
            for card in fast.get("cards", []):
                handle = str(card.get("handle") or "").lower().lstrip("@")
                if handle and handle == wanted:
                    return card
            return {}
        if not allow_nav:
            return {}
        self.open_my_tasks()
        for card in self.my_tasks().get("cards", []):
            handle = str(card.get("handle") or "").lower().lstrip("@")
            if handle and handle == wanted:
                return card
        return {}

    def select_task(self, handle: str) -> bool:
        """Select a task in the cabinet.

        The cabinet shows the card of one task at a time, so the row of the
        task has to be clicked before its links and its confirm button are
        on the screen.
        """
        wanted = (handle or "").lower().lstrip("@")
        if not wanted:
            return False
        try:
            row = self.page.locator("[data-prbot-mytask='%s']" % wanted).first
            if not row.count():
                self.my_tasks()
                row = self.page.locator("[data-prbot-mytask='%s']" % wanted).first
            if not row.count():
                tab = self.page.locator("button.nrow.st[data-st='in_progress']").first
                if tab.count() and tab.is_visible() and click_safe(tab, timeout_ms=3000):
                    self.page.wait_for_timeout(1200)
                    self.my_tasks()
                    row = self.page.locator("[data-prbot-mytask='%s']" % wanted).first
            if row.count() and click_safe(row):
                self.page.wait_for_timeout(1400)
                log.info("pr.social: the card of %s is on the screen", wanted)
                return True
            # Fall back to screen perception if markup uses non-.trow elements
            state = self.perceive(wanted)
            hits = state.get("target_hits") or []
            if hits and brain.click_hit(self.page, hits[0].get("hit", "")):
                self.page.wait_for_timeout(1400)
                log.info("pr.social: the card of %s is on the screen (brain)", wanted)
                return True
            return False
        except Exception as exc:  # noqa: BLE001
            log.debug("could not select %s: %s", wanted, exc)
            return False

    def restriction(self) -> str:
        """Restriction banner shown when the account may not take tasks."""
        try:
            body = self.page.inner_text("body") or ""
        except Exception:  # noqa: BLE001
            return ""
        body = re.sub(r"[\u200e\u200f\u2066-\u2069]", " ", body)
        match = re.search(r"(حسابك مقيّد\.[^\n]{0,90}?التقييد)", body)
        if match:
            return normalize_space(match.group(1))
        match = re.search(r"(حسابك مقيّد[^\n]{0,80})", body)
        return normalize_space(match.group(1)) if match else ""

    def limit_state(self) -> dict[str, Any]:
        """Detect the hourly limit of the platform.

        When the account reaches the tasks-per-hour limit the site shows a
        countdown of minutes.  The bot waits that time out and then goes
        back to the task list instead of stopping.
        """
        try:
            body = self.page.inner_text("body") or ""
        except Exception:  # noqa: BLE001
            return {"limited": False, "minutes": 0, "text": ""}
        body = re.sub(r"[\u200e\u200f\u2066-\u2069]", " ", body)
        body = normalize_space(body)
        minutes = 0
        match = re.search(r"(\d+)\s*(دقيقة|دقائق|دقيقه|minutes?|mins?)", body, re.I)
        if match:
            try:
                minutes = int(match.group(1))
            except ValueError:
                minutes = 0
        # the limit needs a phrase of its own *and* a countdown, otherwise
        # a normal task text ("أعد المحاولة بعد ...") could stop the bot
        notice = ""
        for pattern in (
            r"([^ ]{0,40}الحد الأقصى[^ ]{0,80})",
            r"([^ ]{0,40}وصلت إلى الحد[^ ]{0,80})",
            r"([^ ]{0,40}تجاوزت الحد[^ ]{0,80})",
            r"([^ ]{0,40}محاولات مجانية[^ ]{0,80})",
            r"([^ ]{0,40}الحد الساعة[^ ]{0,80})",
            r"([^ ]{0,40}(reach the limit|try again later)[^ ]{0,80})",
        ):
            found = re.search(pattern, body, re.I)
            if found:
                notice = found.group(1).strip()
                break
        limited = bool(notice and minutes)
        return {"limited": limited, "minutes": minutes, "text": notice}

    def task_blocked(self) -> bool:
        """True when the platform says another task is still running."""
        try:
            body = re.sub(r"[\u200e\u200f\u2066-\u2069]", " ", self.page.inner_text("body") or "")
        except Exception:  # noqa: BLE001
            return False
        return bool(re.search(r"(مهمة أخرى قيد التنفيذ|مهمة اخري قيد التنفيذ)", body))

    def return_and_confirm(
        self, target: str, card_id: str = "", check_tasks_first: bool = True, sequence: list[str] | None = None
    ) -> dict[str, Any]:
        """Keep the already-open pr.social window as primary, inspect it first, and click Verify.

        Returns:
          {'status': 'confirmed' | 'already_verdict' | 'not_found', 'verdict': str, 'state': dict}
        """
        clean_target = (target or "").strip().lstrip("@")
        self.focus_open_window()
        cur_url = (self.page.url or "").lower()

        # 0) Keep the already-open pr.social window intact and check it first (no reload / no navigation away)
        if self.base.lower() in cur_url and "/login" not in cur_url:
            if "/tasks" in cur_url or "/my-tasks" in cur_url or brain.perceive(self.page, clean_target).get("modal", {}).get("open"):
                res0 = brain.try_verify_on_current_screen(self.page, clean_target)
                if res0["status"] != "not_here":
                    return res0
                if brain.recover_with_ai(
                    self.page,
                    clean_target,
                    goal="verify_task",
                    sequence=(sequence or []) + ["check_open_window_first"],
                ):
                    res_ai0 = brain.try_verify_on_current_screen(self.page, clean_target)
                    if res_ai0["status"] != "not_here":
                        return res_ai0

        # 1) Navigate to /tasks ONLY when we aren't already sitting on /tasks
        if check_tasks_first and (self.base.lower() not in cur_url or "/tasks" not in cur_url):
            log.info("brain: returning to pr.social/tasks to look for @%s", clean_target)
            self._goto_retry(self.base + self.tasks_path)
            self.page.wait_for_timeout(250)
            if "/login" in (self.page.url or ""):
                raise RuntimeError("pr.social session expired (redirected to /login)")
            res_tasks = brain.try_verify_on_current_screen(self.page, clean_target)
            if res_tasks["status"] != "not_here":
                return res_tasks

        # 2) Fallback: open /my-tasks ONLY if the open /tasks window did not show the active task
        self.open_my_tasks()
        if clean_target:
            try:
                self.select_task(clean_target)
            except Exception:  # noqa: BLE001
                pass
        res_my = brain.inspect_my_tasks_and_confirm(self.page, clean_target)
        if res_my["status"] != "not_here":
            return res_my

        # 3) Diagnose cleanly instead of reloading /my-tasks in a 60s-240s loop
        state = res_my.get("state") or self.perceive(clean_target)
        log.warning(
            "brain: verify button not found for @%s | %s | visible_actions=%s",
            clean_target,
            state.get("summary"),
            state.get("visible_actions", [])[:10],
        )
        self.dump("verify_not_found_%s" % (clean_target or "unknown"))
        return {"status": "not_found", "verdict": "", "state": state}

    def confirm_task(self, card_id: str = "", handle: str = "", wait_sec: int = 16) -> bool:
        """Press the platform's own 'verify my follow' button."""
        selectors = []
        if card_id:
            selectors.append("[data-prbot-card='%s'] [data-go='apicheck']" % card_id)
        if handle:
            selectors.append("[data-prbot-mytask='%s'] [data-go='apicheck']" % handle)
        selectors.append("[data-prbot-panel='1'] [data-go='apicheck']")
        selectors.append("[data-go='apicheck']")
        sleep_jitter(0.6, 1.2)
        deadline = time.time() + max(0, wait_sec)
        while True:
            state = self.perceive(handle)
            hit = brain.find_verify_for_target(state, handle)
            if hit and brain.click_hit(self.page, hit, once=True):
                self.page.wait_for_timeout(2000)
                log.info("pr.social: 'verify my follow' pressed")
                return True
            for selector in selectors:
                try:
                    for btn in self.page.locator(selector).locator("visible=true").all()[:6]:
                        if click_once(btn):
                            self.page.wait_for_timeout(2000)
                            log.info("pr.social: 'verify my follow' pressed")
                            return True
                except Exception:  # noqa: BLE001
                    continue
            try:
                for text_btn in self.page.locator("button, [role='button']").filter(has_text=CONFIRM_BTN_RE).locator("visible=true").all()[:6]:
                    if click_once(text_btn):
                        self.page.wait_for_timeout(2000)
                        log.info("pr.social: 'verify my follow' pressed (text)")
                        return True
            except Exception:  # noqa: BLE001
                pass
            if time.time() >= deadline:
                break
            log.info("pr.social: waiting briefly for the confirm button (%s)", state.get("summary"))
            self.page.wait_for_timeout(3000)
        log.info("pr.social: no confirm button on screen")
        return False

    def has_confirm_button(self) -> bool:
        """True when any visible verify/confirm button is on the screen."""
        try:
            if self.page.locator("[data-go='apicheck']").locator("visible=true").count() > 0:
                return True
        except Exception:  # noqa: BLE001
            pass
        try:
            return self.page.locator("button, [role='button']").filter(has_text=CONFIRM_BTN_RE).locator("visible=true").count() > 0
        except Exception:  # noqa: BLE001
            return False

    def has_start_button(self, card_id: str = "") -> bool:
        """Non-blocking check whether a visible 'بدء / start' button is shown."""
        for btn in self._task_buttons(""):
            try:
                if not btn.is_visible():
                    continue
                label = (btn.inner_text() or "").strip()
            except Exception:  # noqa: BLE001
                continue
            if re.search(r"(بدء|ابدأ|إبدأ|start)", label, re.I) and (PRICE_RE.search(label) or len(label) < 28):
                return True
        return False

    def follow_review_hold(self) -> str:
        """Detect temporary platform hold while reviewing recently sent follows.

        Example notice on pr.social:
        'جارِ التحقق من متابعاتك — يُرجى الانتظار بضع دقائق: نتحقق من المتابعات التي أرسلتها...'
        """
        raw = ""
        try:
            info = self.modal_info()
            raw = str(info.get("text") or "")
        except Exception:  # noqa: BLE001
            raw = ""
        if not raw:
            try:
                raw = self.page.inner_text("body") or ""
            except Exception:  # noqa: BLE001
                return ""
        clean = re.sub(r"[\u064b-\u065f\u0670\u0640\u200e\u200f\u2066-\u2069]", "", raw)
        clean = re.sub(r"[أإآ]", "ا", clean)
        clean = normalize_space(clean)
        for pattern in (
            r"(جار[يٍ]?\s*التحقق\s*من\s*متابعاتك[^.]{0,160})",
            r"(نتحقق\s*من\s*المتابعات\s*التي\s*ارسلتها[^.]{0,120})",
            r"(يرجى\s*الانتظار\s*بضع\s*دقائق[^.\n]{0,140}المتابعات[^.\n]{0,80})",
            r"(verifying\s*your\s*follows[^.]{0,140})",
        ):
            m = re.search(pattern, clean, re.I)
            if m:
                return m.group(1).strip()
        return ""

    def refusal_message(self) -> str:
        """The reason the platform gives when it refuses to start a task."""
        try:
            raw = self.page.inner_text("body") or ""
        except Exception:  # noqa: BLE001
            return ""
        clean = re.sub(r"[\u064b-\u065f\u0670\u0640\u200e\u200f\u2066-\u2069]", "", raw)
        clean = re.sub(r"[أإآ]", "ا", clean)
        clean = normalize_space(clean)
        for pattern in (
            r"([^.]{0,40}كل الاماكن محجوزة[^.]{0,80})",
            r"([^.]{0,40}جميع الاماكن محجوزة[^.]{0,80})",
            r"([^.]{0,40}حجز اخر مكان[^.]{0,80})",
            r"([^.]{0,40}لا توجد اماكن[^.]{0,80})",
            r"([^.]{0,40}انتهت الاماكن[^.]{0,80})",
            r"([^.]{0,40}مهمة اخرى قيد التنفيذ[^.]{0,80})",
            r"([^.]{0,40}(all places.*booked|no places left)[^.]{0,80})",
        ):
            found = re.search(pattern, clean, re.I)
            if found:
                return normalize_space(found.group(1))
        return ""

    def has_next_button(self) -> bool:
        """True when the 'المهمة التالية' button is currently visible on screen."""
        try:
            if self.page.locator("[data-go='next']").locator("visible=true").count() > 0:
                return True
        except Exception:  # noqa: BLE001
            pass
        try:
            return (
                self.page.locator("button, a[role='button'], [role='button']")
                .filter(has_text=re.compile(r"(المهمة التالية|المهمة التالي|next task)", re.I))
                .locator("visible=true")
                .count()
                > 0
            )
        except Exception:  # noqa: BLE001
            return False

    def next_task(self) -> bool:
        """Press 'المهمة التالية' right away and wait briefly for the next task card to render."""
        btn = find_first(
            self.page,
            [Spec("css", "[data-go='next']")]
            + [Spec("role", "button", name=re.compile(r"(المهمة التالية|المهمة التالي|التالية|next task)", re.I))],
            timeout_ms=2500,
        )
        if btn is None:
            return False
        if not click_safe(btn, timeout_ms=3000):
            return False
        self.page.wait_for_timeout(180)
        deadline = time.time() + 1.8
        while time.time() < deadline:
            try:
                if self.has_start_button("") or self.modal_info("").get("found"):
                    break
            except Exception:  # noqa: BLE001
                break
            self.page.wait_for_timeout(150)
        log.info("pr.social: moving straight to next task")
        return True

    def cancel_task(self) -> bool:
        """Cancel the open task (used to clean up a task nobody finished)."""
        specs = [
            Spec("css", "[data-go='cancel']"),
            Spec("role", "button", name=re.compile(r"(إلغاء المهمة|الغاء المهمة)", re.I)),
        ]
        btn = find_first(self.page, specs, timeout_ms=6000)
        if btn is None:
            return False
        if not click_safe(btn):
            return False
        self.page.wait_for_timeout(2000)
        log.info("pr.social: task cancelled")
        return True

    def wait_verification(self, timeout_sec: int, poll_sec: int = 5) -> str:
        """Wait until the platform confirms the task (or times out)."""
        deadline = time.time() + timeout_sec
        last = ""
        while time.time() < deadline:
            info = self.modal_info()
            text = info.get("text", "")
            if text and text != last:
                last = text
            status = info.get("status", "new")
            if status == "done":
                log.info("pr.social: task marked complete")
                return "done"
            if re.search(r"(جار التحقق|جارٍ التحقق|verifying|جار التحويل)", text, re.I):
                log.info("pr.social: verifying...")
            if re.search(r"(رابط لا يعمل|link does not work)", text, re.I):
                return "broken_link"
            time.sleep(poll_sec)
        log.warning("pr.social: verification timeout")
        return "timeout"

    def close_modal(self) -> None:
        for spec in [
            Spec("role", "button", name=re.compile(r"(إلغاء|close|إغلاق|x)", re.I)),
            Spec("css", "[aria-label='Close' i]"),
            Spec("css", "[class*='close' i]"),
        ]:
            btn = find_first(self.page, [spec], timeout_ms=2500)
            if btn is not None and click_safe(btn):
                break
        for _ in range(3):
            self.page.keyboard.press("Escape")
            self.page.wait_for_timeout(400)
            if not self._modal_open():
                return
        try:
            self.page.mouse.click(4, 4)
            self.page.wait_for_timeout(600)
        except Exception:  # noqa: BLE001
            pass

    def _modal_open(self) -> bool:
        try:
            return bool(self.page.evaluate(JS_MODAL_OPEN))
        except Exception:  # noqa: BLE001
            return False

    def report_broken(self) -> None:
        btn = find_first(
            self.page,
            [
                Spec("role", "button", name=re.compile(r"(الرابط لا يعمل|رابط لا يعمل|link does not work)", re.I)),
                Spec("text", "الرابط لا يعمل"),
            ],
            timeout_ms=4000,
        )
        if btn is not None:
            click_safe(btn)

    def balance(self) -> float:
        """Read the account balance.

        The dashboard paints the wallet from the session endpoint the page
        itself calls, so the number is read from there.  Scraping the markup
        is unreliable: the cabinet is full of unrelated numbers (counters,
        totals) and reading them by position returns the wrong value.
        """
        if "/dashboard" not in self.page.url:
            try:
                self.page.goto(self.base + "/dashboard", wait_until="domcontentloaded")
                self.page.wait_for_timeout(1500)
            except Exception as exc:  # noqa: BLE001
                log.debug("dashboard open failed: %s", exc)
        try:
            payload = self.page.evaluate(
                "async () => { const r = await fetch('/api/auth/me', {credentials: 'include'});"
                " if (!r.ok) return null; const j = await r.json();"
                " return j && j.user && j.user.balance != null ? j.user.balance : null; }"
            )
            if payload is not None:
                return float(payload)
        except Exception as exc:  # noqa: BLE001
            log.debug("balance fetch failed: %s", exc)
        # last resort: the amount rendered next to the balance label
        try:
            raw = self.page.evaluate(JS_BALANCE) or ""
            value = price_of(raw)
            if 0 < value < 1000000:
                return value
        except Exception:  # noqa: BLE001
            pass
        return -1.0

    def dump(self, name: str) -> str:
        return dump_dom(self.page, self.state_dir, name)
