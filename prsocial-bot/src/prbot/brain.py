"""Screen Perception & Decision Brain for pr.social.

Reads the live page DOM (modals, alerts, buttons, tabs, loading states, and
matching task cards) so every navigation and click decision is grounded in what
is actually visible on the screen instead of blind CSS assumptions or reload loops.
"""
from __future__ import annotations

import os
import re
import time
from typing import Any

from .locators import click_once, click_safe
from .util import get_logger

log = get_logger("brain")
_LEDGER = None


def bind_ledger(ledger) -> None:
    """Attach a Ledger instance so AI recovery can cache and reuse learned selectors."""
    global _LEDGER
    _LEDGER = ledger

_JS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "js")
with open(os.path.join(_JS_DIR, "perceive.js"), "r", encoding="utf-8") as _fh:
    JS_PERCEIVE = _fh.read()
with open(os.path.join(_JS_DIR, "ig_perceive.js"), "r", encoding="utf-8") as _fh:
    JS_IG_PERCEIVE = _fh.read()


def perceive(page, target: str = "") -> dict[str, Any]:
    """Inspect the live page and return a structured view of what is on screen."""
    clean_target = (target or "").strip().lstrip("@")
    try:
        state = page.evaluate(JS_PERCEIVE, clean_target) or {}
    except Exception as exc:  # noqa: BLE001
        log.debug("perceive failed: %s", exc)
        return {
            "url": getattr(page, "url", "") or "",
            "path": "",
            "loading": False,
            "modal": {"open": False, "buttons": [], "verdict": "", "handle": ""},
            "verify_buttons": [],
            "next_buttons": [],
            "tabs": [],
            "target_hits": [],
            "active_hits": [],
            "alerts": [],
            "visible_actions": [],
            "summary": "perceive_error: %s" % exc,
        }
    state["summary"] = summarize(state, clean_target)
    return state


def summarize(state: dict[str, Any], target: str = "") -> str:
    """Compact one-line description of the current screen for logs."""
    path = state.get("path") or state.get("url") or "?"
    modal = state.get("modal") or {}
    if modal.get("open"):
        m_desc = "modal(%s:%s)" % (
            modal.get("handle") or "?",
            modal.get("verdict") or ("verify" if modal.get("has_verify") else "open"),
        )
    else:
        m_desc = "modal=none"
    parts = [
        "path=%s" % path,
        m_desc,
        "vfy=%d" % len(state.get("verify_buttons") or []),
        "cnt=%d" % len(state.get("continue_buttons") or []),
        "tgt_hits=%d" % len(state.get("target_hits") or []),
        "act_hits=%d" % len(state.get("active_hits") or []),
    ]
    if state.get("loading"):
        parts.append("loading=1")
    alerts = state.get("alerts") or []
    if alerts:
        parts.append("alerts=%s" % ",".join(alerts))
    return " ".join(parts)


def wait_settled(page, target: str = "", timeout_sec: float = 8.0, require_content: bool = False) -> dict[str, Any]:
    """Wait until loading spinners clear (and optionally rows/panel appear)."""
    deadline = time.time() + max(1.0, float(timeout_sec))
    last = perceive(page, target)
    while time.time() < deadline:
        loading = bool(last.get("loading"))
        has_content = bool(
            (last.get("modal") or {}).get("open")
            or last.get("verify_buttons")
            or last.get("target_hits")
            or last.get("active_hits")
            or not require_content
        )
        if not loading and has_content:
            return last
        page.wait_for_timeout(350)
        last = perceive(page, target)
    return last


def click_hit(page, hit_id: str, once: bool = False, timeout_ms: int = 6000) -> bool:
    """Click the exact visible element tagged with data-prbot-hit=<hit_id>."""
    if not hit_id:
        return False
    try:
        loc = page.locator("[data-prbot-hit='%s']" % hit_id).first
        if not loc.count():
            return False
        return click_once(loc, timeout_ms=timeout_ms) if once else click_safe(loc, timeout_ms=timeout_ms)
    except Exception as exc:  # noqa: BLE001
        log.debug("click_hit(%s) failed: %s", hit_id, exc)
        return False


def modal_matches(modal: dict[str, Any], target: str) -> bool:
    """True when an open modal belongs to target (or specifies no conflicting handle)."""
    if not modal or not modal.get("open"):
        return False
    wanted = (target or "").lower().lstrip("@").strip()
    mhandle = (modal.get("handle") or "").lower().lstrip("@").strip()
    if not wanted or not mhandle:
        return True
    return mhandle == wanted


def find_verify_for_target(state: dict[str, Any], target: str) -> str:
    """Return the hit_id of a visible Verify button belonging to target, else ''."""
    modal = state.get("modal") or {}
    wanted = (target or "").lower().lstrip("@").strip()
    mhandle = (modal.get("handle") or "").lower().lstrip("@").strip()
    verify_btns = state.get("verify_buttons") or []
    if not verify_btns:
        return ""
    if modal.get("open"):
        if wanted and mhandle and mhandle != wanted:
            return ""
        for b in verify_btns:
            if b.get("in_modal"):
                return b.get("hit") or ""
    if not mhandle or not wanted or mhandle == wanted:
        return verify_btns[0].get("hit") or ""
    return ""


def _pick_tab(tabs: list[dict[str, Any]], want_st: str, label_re: str) -> dict[str, Any] | None:
    for tab in tabs or []:
        if want_st and (tab.get("data_st") or "").lower() == want_st.lower():
            return tab
    rx = re.compile(label_re, re.I)
    for tab in tabs or []:
        if rx.search(tab.get("text") or ""):
            return tab
    return None


def _wait_for_modal_change(page, target: str, want_verdict: bool = False, timeout_sec: float = 2.5) -> dict[str, Any]:
    """Poll quickly until a modal verdict or verify button appears, avoiding fixed multi-second sleeps."""
    deadline = time.time() + max(0.3, float(timeout_sec))
    last = perceive(page, target)
    while time.time() < deadline:
        modal = last.get("modal") or {}
        if want_verdict:
            if modal_matches(modal, target) and modal.get("verdict") in ("submitted_review", "review", "paid", "rejected"):
                return last
        else:
            if find_verify_for_target(last, target):
                return last
            if modal_matches(modal, target) and modal.get("verdict") in ("submitted_review", "review", "paid", "rejected"):
                return last
        page.wait_for_timeout(200)
        last = perceive(page, target)
    return last


def try_verify_on_current_screen(page, target: str) -> dict[str, Any]:
    """Inspect current screen; click Verify if visible for target or click matching card first.

    Returns dict with keys:
      status: 'confirmed' | 'already_verdict' | 'not_here'
      verdict: '' | 'paid' | 'rejected' | 'submitted_review' | 'review'
      state: latest ScreenState
    """
    clean_target = (target or "").strip().lstrip("@")
    state = wait_settled(page, clean_target, timeout_sec=5.0, require_content=False)
    log.info("brain: %s", state.get("summary"))

    # 1) Verify button ALREADY visible for our target?
    hit = find_verify_for_target(state, clean_target)
    if hit:
        if click_hit(page, hit, once=True):
            log.info("brain: clicked 'verify my follow' on %s", state.get("path") or state.get("url"))
            after = _wait_for_modal_change(page, clean_target, want_verdict=True, timeout_sec=2.0)
            return {"status": "confirmed", "verdict": (after.get("modal") or {}).get("verdict", ""), "state": after}

    # 2) Modal ALREADY shows final/review verdict for our target?
    modal = state.get("modal") or {}
    if modal_matches(modal, clean_target) and modal.get("verdict") in ("submitted_review", "review", "paid", "rejected"):
        return {"status": "already_verdict", "verdict": modal.get("verdict", ""), "state": state}

    # 3) If page refreshed and shows 'مهمة قيد التنفيذ' banner with 'مواصلة' button, click 'مواصلة'!
    for cnt in (state.get("continue_buttons") or [])[:2]:
        log.info("brain: clicking 'مواصلة' banner (%s)", cnt.get("context", "")[:80])
        if not click_hit(page, cnt.get("hit", "")):
            continue
        after = _wait_for_modal_change(page, clean_target, want_verdict=False, timeout_sec=3.0)
        log.info("brain: after 'مواصلة' -> %s", after.get("summary"))
        hit2 = find_verify_for_target(after, clean_target)
        if hit2 and click_hit(page, hit2, once=True):
            log.info("brain: clicked 'verify my follow' after 'مواصلة' for @%s", clean_target)
            final_s = _wait_for_modal_change(page, clean_target, want_verdict=True, timeout_sec=2.0)
            return {"status": "confirmed", "verdict": (final_s.get("modal") or {}).get("verdict", ""), "state": final_s}
        amodal = after.get("modal") or {}
        if modal_matches(amodal, clean_target) and amodal.get("verdict") in ("submitted_review", "review", "paid", "rejected"):
            return {"status": "already_verdict", "verdict": amodal.get("verdict", ""), "state": after}

    # 4) Matching target row/card or in-progress banner visible on current screen? Click it!
    seen_targets = state.get("target_hits") or []
    in_prog_targets = [t for t in seen_targets if t.get("verdict") == "in_progress"]
    to_try = in_prog_targets[:2] if in_prog_targets else seen_targets[:1]
    for tgt in to_try:
        log.info("brain: clicking matching card/row for @%s (%s)", clean_target, tgt.get("text", "")[:70])
        if not click_hit(page, tgt.get("hit", "")):
            continue
        after = _wait_for_modal_change(page, clean_target, want_verdict=False, timeout_sec=3.5)
        log.info("brain: after card click -> %s", after.get("summary"))
        hit2 = find_verify_for_target(after, clean_target)
        if hit2 and click_hit(page, hit2, once=True):
            log.info("brain: clicked 'verify my follow' after opening @%s", clean_target)
            final_s = _wait_for_modal_change(page, clean_target, want_verdict=True, timeout_sec=2.4)
            return {"status": "confirmed", "verdict": (final_s.get("modal") or {}).get("verdict", ""), "state": final_s}
        amodal = after.get("modal") or {}
        if modal_matches(amodal, clean_target) and amodal.get("verdict") in ("submitted_review", "review", "paid", "rejected"):
            return {"status": "already_verdict", "verdict": amodal.get("verdict", ""), "state": after}

    # 5) If banner showed 'مهمة قيد التنفيذ' without a matched full handle (truncated banner)
    for act in (state.get("active_hits") or [])[:1]:
        log.info("brain: clicking 'قيد التنفيذ' banner (%s)", act.get("text", "")[:70])
        if not click_hit(page, act.get("hit", "")):
            continue
        after = _wait_for_modal_change(page, clean_target, want_verdict=False, timeout_sec=3.5)
        hit3 = find_verify_for_target(after, clean_target)
        if hit3 and click_hit(page, hit3, once=True):
            log.info("brain: clicked 'verify my follow' from active banner for @%s", clean_target)
            final_s = _wait_for_modal_change(page, clean_target, want_verdict=True, timeout_sec=2.4)
            return {"status": "confirmed", "verdict": (final_s.get("modal") or {}).get("verdict", ""), "state": final_s}
        amodal = after.get("modal") or {}
        if modal_matches(amodal, clean_target) and amodal.get("verdict") in ("submitted_review", "review", "paid", "rejected"):
            return {"status": "already_verdict", "verdict": amodal.get("verdict", ""), "state": after}

    return {"status": "not_here", "verdict": "", "state": state}


def click_next_task(page, pre_state: dict[str, Any] | None = None) -> dict[str, Any]:
    """Click 'المهمة التالية' when visible in the review modal, returning the new screen state."""
    state = pre_state if pre_state is not None else perceive(page, "")
    nxt = (state.get("next_buttons") or [])
    if not nxt:
        return {"clicked": False, "state": state}
    if not click_hit(page, nxt[0].get("hit", "")):
        return {"clicked": False, "state": state}
    log.info("brain: clicked 'المهمة التالية' from modal")
    page.wait_for_timeout(200)
    after = wait_settled(page, "", timeout_sec=3.0, require_content=False)
    log.info("brain: after 'المهمة التالية' -> %s", after.get("summary"))
    return {"clicked": True, "state": after}


def inspect_my_tasks_and_confirm(page, target: str) -> dict[str, Any]:
    """Smartly find target task across tabs on /my-tasks and confirm or read its verdict."""
    clean_target = (target or "").strip().lstrip("@")
    res = try_verify_on_current_screen(page, clean_target)
    if res["status"] != "not_here":
        return res

    state = res["state"]
    tabs = state.get("tabs") or []

    # Try 'قيد التنفيذ' (in_progress) tab if target wasn't visible yet
    in_prog_tab = _pick_tab(tabs, "in_progress", r"قيد التنفيذ|in\s*progress")
    if in_prog_tab is not None and not in_prog_tab.get("active"):
        cnt = in_prog_tab.get("count")
        if cnt is None or cnt > 0:
            log.info("brain: switching to 'قيد التنفيذ' tab (%s)", in_prog_tab.get("text"))
            if click_hit(page, in_prog_tab.get("hit", "")):
                page.wait_for_timeout(1200)
                res2 = try_verify_on_current_screen(page, clean_target)
                if res2["status"] != "not_here":
                    return res2
                state = res2["state"]

    # If target handle wasn't matched by text on /my-tasks, look for any visible 'قيد التنفيذ' card/row
    for act in (state.get("active_hits") or [])[:2]:
        log.info("brain: inspecting active 'قيد التنفيذ' row (%s)", act.get("text", "")[:70])
        if not click_hit(page, act.get("hit", "")):
            continue
        page.wait_for_timeout(300)
        after = _wait_for_modal_change(page, clean_target, want_verdict=False, timeout_sec=3.0)
        hit = find_verify_for_target(after, clean_target)
        if hit and click_hit(page, hit, once=True):
            log.info("brain: clicked 'verify my follow' from active row")
            final_s = _wait_for_modal_change(page, clean_target, want_verdict=True, timeout_sec=2.4)
            return {"status": "confirmed", "verdict": (final_s.get("modal") or {}).get("verdict", ""), "state": final_s}

    # Check if the task already transitioned to review or paid tabs
    for tab_spec in (("pending_review", r"قيد المراجعة|review"), ("approved", r"تم الدفع|paid")):
        tab = _pick_tab(state.get("tabs") or [], tab_spec[0], tab_spec[1])
        if tab is None:
            continue
        if tab.get("count") == 0:
            continue
        if not tab.get("active"):
            if not click_hit(page, tab.get("hit", "")):
                continue
            page.wait_for_timeout(1000)
        checked = wait_settled(page, clean_target, timeout_sec=3.0, require_content=False)
        hits = checked.get("target_hits") or []
        if hits:
            verdict = hits[0].get("verdict") or ("review" if tab_spec[0] == "pending_review" else "paid")
            log.info("brain: found @%s already in tab '%s' (verdict=%s)", clean_target, tab.get("text"), verdict)
            return {"status": "already_verdict", "verdict": verdict, "state": checked}

    if recover_with_ai(page, clean_target):
        res_ai = try_verify_on_current_screen(page, clean_target)
        if res_ai["status"] != "not_here":
            return res_ai

    return {"status": "not_here", "verdict": "", "state": state}


def perceive_instagram(page) -> dict[str, Any]:
    """Inspect the live Instagram page DOM and classify popups, rate limits, and action buttons."""
    try:
        return page.evaluate(JS_IG_PERCEIVE) or {"screen": "unknown"}
    except Exception as exc:  # noqa: BLE001
        log.debug("perceive_instagram failed: %s", exc)
        return {"screen": "unknown", "dismiss_buttons": [], "follow_buttons": [], "following_buttons": []}


def click_ig_hit(page, hit_id: str, timeout_ms: int = 5000) -> bool:
    """Click a tagged Instagram element identified by data-prbot-ighit."""
    if not hit_id:
        return False
    try:
        loc = page.locator("[data-prbot-ighit='%s']" % hit_id).first
        if not loc.count():
            return False
        return click_safe(loc, timeout_ms=timeout_ms)
    except Exception as exc:  # noqa: BLE001
        log.debug("click_ig_hit(%s) failed: %s", hit_id, exc)
        return False


_JS_SIG = """
([attr, hitId]) => {
  const el = document.querySelector(`[${attr}="${hitId}"]`);
  if (!el) return null;
  const tag = (el.tagName || 'button').toLowerCase();
  const id = (el.id || '').trim();
  const dgo = (el.getAttribute('data-go') || '').trim();
  const dst = (el.getAttribute('data-st') || '').trim();
  const aria = (el.getAttribute('aria-label') || '').trim();
  const txt = (el.innerText || '').replace(/\\s+/g, ' ').trim().slice(0, 80);
  let sel = '';
  if (id && /^[A-Za-z_][A-Za-z0-9_-]*$/.test(id)) sel = '#' + id;
  else if (dgo) sel = `${tag}[data-go="${dgo.replace(/"/g, '')}"]`;
  else if (dst) sel = `${tag}[data-st="${dst.replace(/"/g, '')}"]`;
  else if (aria) sel = `${tag}[aria-label="${aria.replace(/"/g, '')}"]`;
  return { selector: sel, text: txt };
}
"""


def _extract_selector_signature(page, attr: str, hit_id: str) -> dict[str, str]:
    try:
        res = page.evaluate(_JS_SIG, [attr, hit_id]) or {}
        return {"selector": str(res.get("selector") or ""), "text": str(res.get("text") or "")}
    except Exception:  # noqa: BLE001
        return {"selector": "", "text": ""}


def _try_learned_recovery(page, target_site: str, goal: str) -> bool:
    if _LEDGER is None:
        return False
    try:
        rows = _LEDGER.lookup_selectors(target_site, goal)
    except Exception:  # noqa: BLE001
        return False
    for row in rows:
        sel = row.get("selector") or ""
        hint = row.get("text_hint") or ""
        loc = None
        try:
            if sel:
                cand = page.locator(sel).locator("visible=true").first
                if cand.count():
                    loc = cand
            if loc is None and hint and len(hint) >= 2:
                cand = page.locator("button, a[role='button'], [role='button']").filter(has_text=hint[:40]).locator("visible=true").first
                if cand.count():
                    loc = cand
            if loc is not None and click_safe(loc, timeout_ms=4000):
                log.info("brain: self-healed via cached selector (%s -> %s)", goal, sel or hint[:30])
                _LEDGER.remember_selector(
                    row["pattern_key"], target_site, goal, "click", sel or f"text:{hint[:40]}", hint
                )
                page.wait_for_timeout(800)
                return True
        except Exception:  # noqa: BLE001
            continue
    return False


def _save_learned(target_site: str, goal: str, sig: dict[str, str]) -> None:
    if _LEDGER is None:
        return
    sel = (sig.get("selector") or "").strip()
    txt = (sig.get("text") or "").strip()
    spec = sel or (f"text:{txt[:40]}" if txt else "")
    if not spec:
        return
    key = f"{target_site}:{goal}:{spec}"
    try:
        _LEDGER.remember_selector(key, target_site, goal, "click", spec, txt)
    except Exception:  # noqa: BLE001
        pass


def recover_with_ai(
    page,
    target: str,
    goal: str = "verify_task",
    sequence: list[str] | None = None,
) -> bool:
    """Self-healing recovery: try learned selectors first, then ask Gemini once and cache the winner."""
    if _try_learned_recovery(page, "prsocial", goal):
        return True

    from . import brain_ai

    if not brain_ai.available():
        return False
    state = perceive(page, target)
    decision = brain_ai.decide_recovery(state, target, goal=goal, sequence=sequence)
    if not decision:
        return False
    act = decision.get("action")
    if act == "click" and decision.get("hit"):
        sig = _extract_selector_signature(page, "data-prbot-hit", decision["hit"])
        if click_hit(page, decision["hit"]):
            _save_learned("prsocial", goal, sig)
            page.wait_for_timeout(900)
            return True
    elif act == "open_tasks":
        try:
            url = str(page.url or "")
            base = url.split("/tasks")[0].split("/my-tasks")[0].rstrip("/")
            if base.startswith("http"):
                page.goto(base + "/tasks", wait_until="domcontentloaded")
                page.wait_for_timeout(800)
                return True
        except Exception:  # noqa: BLE001
            return False
    elif act == "open_my_tasks":
        try:
            url = str(page.url or "")
            base = url.split("/tasks")[0].split("/my-tasks")[0].rstrip("/")
            if base.startswith("http"):
                page.goto(base + "/my-tasks", wait_until="domcontentloaded")
                page.wait_for_timeout(800)
                return True
        except Exception:  # noqa: BLE001
            return False
    elif act == "reload":
        try:
            page.reload(wait_until="domcontentloaded")
            page.wait_for_timeout(1000)
            return True
        except Exception:  # noqa: BLE001
            return False
    elif act == "back":
        try:
            page.go_back(wait_until="domcontentloaded")
            page.wait_for_timeout(800)
            return True
        except Exception:  # noqa: BLE001
            return False
    return False


def recover_ig_with_ai(page, username: str) -> bool:
    """Self-healing Instagram overlay/button recovery with learned selector caching."""
    if _try_learned_recovery(page, "instagram", "ig_overlay_or_follow"):
        return True

    from . import brain_ai

    if not brain_ai.available():
        return False
    ig_state = perceive_instagram(page)
    decision = brain_ai.decide_ig_recovery(ig_state, username)
    if not decision:
        return False
    act = decision.get("action")
    if act == "click" and decision.get("hit"):
        sig = _extract_selector_signature(page, "data-prbot-ighit", decision["hit"])
        if click_ig_hit(page, decision["hit"], timeout_ms=5000):
            _save_learned("instagram", "ig_overlay_or_follow", sig)
            page.wait_for_timeout(900)
            return True
    elif act == "reload":
        try:
            page.reload(wait_until="domcontentloaded")
            page.wait_for_timeout(1000)
            return True
        except Exception:  # noqa: BLE001
            return False
    return False

