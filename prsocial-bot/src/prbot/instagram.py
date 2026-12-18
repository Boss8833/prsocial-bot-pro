"""Instagram actions: follow a profile, like a post."""
from __future__ import annotations

import re
import time
from typing import Optional

from . import brain
from .locators import Spec, click_safe, dump_dom, find_first, page_text
from .util import get_logger, sleep_jitter

log = get_logger("instagram")

_LAST_ISSUE = ""


def last_issue() -> str:
    """Return classification of the last Instagram failure ('', 'login', 'challenge', 'rate_limited', 'unavailable', 'not_found')."""
    return _LAST_ISSUE


# Instagram renders the follow button with its own label.  The Arabic word
# for Following ("أتابعه" / "أتابع" / "تتابع") must NOT be confused with
# the Follow action ("متابعة" / "Follow"), otherwise an already-followed
# profile could be unfollowed or fail verification.
FOLLOW_LABELS = ["متابعة", "متابَعة", "Follow", "تابع", "Follow back", "Follow Back", "متابعة أيضًا", "متابعة أيضاً", "رد المتابعة"]
UNFOLLOW_LABELS = [
    "أتابعه", "تتابعه", "أتابع", "تتابع", "متابِع", "متابَع",
    "جاري المتابعة", "تمت المتابعة", "تم إرسال الطلب", "إلغاء المتابعة",
    "إلغاء المتابعه", "Following", "Requested", "Unfollow",
]
LIKE_LABELS = ["إعجاب", "أعجبني", "اعجبني", "Like"]
UNLIKE_LABELS = ["إلغاء الإعجاب", "إلغاء الاعجاب", "Unlike"]


def _dismiss_popups(page) -> None:
    try:
        ig_s = brain.perceive_instagram(page)
        for btn in (ig_s.get("dismiss_buttons") or [])[:2]:
            if brain.click_ig_hit(page, btn.get("hit", ""), timeout_ms=2000):
                page.wait_for_timeout(500)
    except Exception:  # noqa: BLE001
        pass
    for pat in (
        r"السماح بكل ملفات",
        r"Allow all cookies",
        r"Accept all",
        r"Decline optional cookies",
        r"رفض ملفات تعريف الارتباط",
        r"^\s*(Not now|ليس الآن|Later|لاحقاً|لاحقا)\s*$",
    ):
        try:
            btn = page.locator("button, [role='button']").filter(has_text=re.compile(pat, re.I)).first
            if btn.count() and btn.is_visible():
                click_safe(btn, timeout_ms=2500)
                page.wait_for_timeout(500)
        except Exception:  # noqa: BLE001
            continue


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "")).strip()


def _username_from(url: str) -> str:
    import re as _re

    m = _re.search(r"instagram\.com/([A-Za-z0-9._]+)", url or "")
    if m:
        return m.group(1)
    parts = [p for p in (url or "").split("?")[0].split("/") if p]
    if len(parts) >= 2 and parts[-1].lower() not in ("p", "reel", "tv"):
        return parts[-1]
    return ""


_JS_LABELS = """
(words) => {
  const squash = (s) => (s || '').replace(/\\s+/g, ' ').trim();
  const vis = (el) => !!(el && (el.offsetWidth || el.offsetHeight || el.getClientRects().length));
  const nodes = Array.from(document.querySelectorAll('button, [role="button"], a[role="button"]'));
  for (const el of nodes) {
    if (!vis(el)) continue;
    const own = squash(el.innerText || '');
    if (words.indexOf(own) > -1) return el;
    const aria = squash(el.getAttribute('aria-label') || '');
    if (words.indexOf(aria) > -1) return el;
  }
  return null;
}
"""


def _label_present(page, words: list[str]) -> bool:
  try:
    return bool(page.evaluate(_JS_LABELS, words))
  except Exception:  # noqa: BLE001
    return False


def _click_label(page, words: list[str], timeout_ms: int = 8000) -> bool:
    """Click the button whose label is exactly one of the given words."""
    for word in words:
        pattern = re.compile(r"^\s*%s\s*$" % re.escape(word), re.I)
        for loc in (
            page.get_by_role("button", name=pattern),
            page.locator("button, [role='button']").filter(has_text=pattern),
            page.get_by_text(pattern),
        ):
            try:
                if not loc.count():
                    continue
                first = loc.first
                if not first.is_visible():
                    continue
                if click_safe(first, timeout_ms=timeout_ms):
                    return True
            except Exception as exc:  # noqa: BLE001
                log.debug("label click failed for %s: %s", word, exc)
                continue
    return False


def follow(page, url: str, base_url: str, timeout_sec: int = 45, skip_goto: bool = False) -> bool:
    """Open a profile and press Follow. Returns True when follow is in place.

    When skip_goto=True and the page is already on the target Instagram URL (e.g. reused
    straight from the PR.SOCIAL task link popup), skips reloading the page a second time.
    """
    global _LAST_ISSUE
    _LAST_ISSUE = ""
    if not url:
        _LAST_ISSUE = "not_found"
        return False
    if not url.startswith("http"):
        url = "%s/%s/" % (base_url.rstrip("/"), url.strip("/@"))
    cur_url = ""
    try:
        cur_url = str(page.url or "")
    except Exception:  # noqa: BLE001
        cur_url = ""
    already_there = bool(skip_goto and cur_url and "instagram.com" in cur_url.lower())
    if already_there:
        log.info("instagram: reusing opened tab for %s (skip_goto=True)", cur_url)
        try:
            page.wait_for_load_state("domcontentloaded", timeout=8000)
        except Exception:  # noqa: BLE001
            pass
    else:
        log.info("instagram: following %s", url)
        page.goto(url, wait_until="domcontentloaded")
    _dismiss_popups(page)

    username = _username_from(page.url) or _username_from(url)
    # Wait for Instagram's React profile header to hydrate (poll quickly so fast loads proceed immediately)
    ig_state: dict = {"screen": "unknown"}
    hydrate_deadline = time.time() + min(18, max(8, int(timeout_sec * 0.45)))
    while time.time() < hydrate_deadline:
        ig_state = brain.perceive_instagram(page)
        scr = ig_state.get("screen", "unknown")
        if scr in ("login", "challenge"):
            _LAST_ISSUE = scr
            log.warning("instagram: session redirected to %s (%s)", scr, page.url)
            return False
        if scr == "rate_limited":
            _LAST_ISSUE = "rate_limited"
            log.warning("instagram: temporary action limit / rate limit detected (%s)", ig_state.get("snippet", "")[:120])
            return False
        if scr == "unavailable":
            _LAST_ISSUE = "unavailable"
            log.warning("instagram: profile unavailable for %s", username)
            return False
        if scr in ("already_following", "follow_ready") or _label_present(page, UNFOLLOW_LABELS) or _label_present(page, FOLLOW_LABELS):
            break
        if ig_state.get("dismiss_buttons"):
            _dismiss_popups(page)
        page.wait_for_timeout(250)

    # Scroll only if the follow/following button wasn't already perceived cleanly
    if ig_state.get("screen") not in ("already_following", "follow_ready") and not (ig_state.get("follow_buttons") or []):
        try:
            page.mouse.wheel(0, 220)
            sleep_jitter(0.15, 0.3)
            page.mouse.wheel(0, -220)
        except Exception:  # noqa: BLE001
            pass
        ig_state = brain.perceive_instagram(page)

    if ig_state.get("screen") == "rate_limited":
        _LAST_ISSUE = "rate_limited"
        log.warning("instagram: rate limited before follow click")
        return False
    if ig_state.get("screen") == "already_following" or _label_present(page, UNFOLLOW_LABELS):
        log.info("instagram: already following %s", username)
        sleep_jitter(0.15, 0.35)
        return True

    clicked_follow = False
    for fb in (ig_state.get("follow_buttons") or [])[:1]:
        if brain.click_ig_hit(page, fb.get("hit", ""), timeout_ms=6000):
            clicked_follow = True
            break
    if not clicked_follow:
        clicked_follow = _click_label(page, FOLLOW_LABELS, timeout_ms=8000)

    if not clicked_follow:
        btn = find_first(
            page,
            [Spec("role", "button", name=re.compile(r"^\s*(follow(\s*back)?|متابعة|تابع)", re.I))]
            + [Spec("css", 'button[aria-label*="Follow" i]')]
            + [Spec("css", 'svg[aria-label*="Follow" i]')]
            + [Spec("css", 'a[role="button"][href*="follow"]')]
            + [Spec("css", "span:has-text('Follow')")],
            min(12000, timeout_sec * 1000),
        )
        if btn is None:
            if brain.recover_ig_with_ai(page, username):
                ig_after = brain.perceive_instagram(page)
                if ig_after.get("screen") == "already_following" or _label_present(page, UNFOLLOW_LABELS):
                    log.info("instagram: already following %s after AI recovery", username)
                    return True
                for fb in (ig_after.get("follow_buttons") or [])[:1]:
                    if brain.click_ig_hit(page, fb.get("hit", ""), timeout_ms=5000):
                        clicked_follow = True
                        break
                if not clicked_follow:
                    clicked_follow = _click_label(page, FOLLOW_LABELS, timeout_ms=6000)
            if not clicked_follow:
                _LAST_ISSUE = "not_found"
                log.warning("instagram: follow button not found for %s (url=%s)", username, page.url)
                return False
        elif not click_safe(btn):
            _LAST_ISSUE = "not_found"
            return False

    # Wait until the button turns into "Following / أتابع / أتابعه"; Instagram sometimes
    # drops the first click while hydrating, so reload once before giving up.
    for attempt in range(2):
        deadline = time.time() + (8 if attempt == 0 else 10)
        while time.time() < deadline:
            cur_s = brain.perceive_instagram(page)
            if cur_s.get("screen") == "rate_limited":
                _LAST_ISSUE = "rate_limited"
                log.warning("instagram: rate limit popup appeared right after clicking follow for %s", username)
                return False
            if cur_s.get("screen") == "already_following":
                log.info("instagram: follow confirmed for %s", username)
                sleep_jitter(0.2, 0.4)
                return True
            if cur_s.get("screen") != "follow_ready" and _label_present(page, UNFOLLOW_LABELS):
                log.info("instagram: follow confirmed for %s", username)
                sleep_jitter(0.2, 0.4)
                return True
            if cur_s.get("dismiss_buttons"):
                _dismiss_popups(page)
            page.wait_for_timeout(250)
        if attempt == 0:
            log.info("instagram: reloading %s to check the follow again", username)
            try:
                page.reload(wait_until="domcontentloaded")
                page.wait_for_timeout(1000)
                _dismiss_popups(page)
            except Exception as exc:  # noqa: BLE001
                log.debug("reload failed: %s", exc)
                break
            if _label_present(page, UNFOLLOW_LABELS):
                log.info("instagram: follow confirmed for %s", username)
                sleep_jitter(0.2, 0.4)
                return True
            if not _click_label(page, FOLLOW_LABELS, timeout_ms=6000):
                break

    body = page_text(page)
    if any(w.lower() in body.lower() for w in ("أتابعه", "أتابع", "تتابعه", "Following", "Requested", "إلغاء المتابعة")):
        log.info("instagram: follow confirmed for %s", username)
        sleep_jitter(0.2, 0.4)
        return True
    if re.search(r"try again later|we restrict certain activity|action blocked|حاول مرة أخرى لاحق", body, re.I):
        _LAST_ISSUE = "rate_limited"
    else:
        _LAST_ISSUE = "not_confirmed"
    log.warning("instagram: follow not confirmed for %s (%s)", username, _LAST_ISSUE)
    return False


def like_post(page, post_url: str, timeout_sec: int = 45, skip_goto: bool = False) -> bool:
    """Open a post URL and like the first post on the page."""
    cur_url = ""
    try:
        cur_url = str(page.url or "")
    except Exception:  # noqa: BLE001
        cur_url = ""
    if skip_goto and cur_url and "instagram.com" in cur_url.lower():
        log.info("instagram: reusing opened tab for like %s (skip_goto=True)", cur_url)
        try:
            page.wait_for_load_state("domcontentloaded", timeout=8000)
        except Exception:  # noqa: BLE001
            pass
    else:
        log.info("instagram: liking %s", post_url)
        page.goto(post_url, wait_until="domcontentloaded")
    sleep_jitter(0.4, 0.8)
    _dismiss_popups(page)

    like_specs = (
        [Spec("css", 'svg[aria-label*="Unlike" i]')]
        + [Spec("css", 'button[aria-label*="Unlike" i]')]
        + [Spec("css", 'svg[aria-label*="إلغاء الإعجاب"]')]
        + [Spec("css", 'button[aria-label*="Like" i]')]
        + [Spec("css", 'svg[aria-label*="Like" i]')]
        + [Spec("css", 'div[role="button"][aria-label*="Like" i]')]
        + [Spec("css", 'svg[aria-label*="إعجاب"], svg[aria-label*="أعجبني"]')]
        + [Spec("css", 'button[aria-label*="إعجاب"], button[aria-label*="أعجبني"]')]
    )
    liked_btn = find_first(page, like_specs, timeout_ms=4000)
    if liked_btn is None:
        try:
            page.mouse.wheel(0, 180)
            sleep_jitter(0.2, 0.4)
            page.mouse.wheel(0, -180)
        except Exception:  # noqa: BLE001
            pass
        liked_btn = find_first(page, like_specs, timeout_ms=10000)
    if liked_btn is not None:
        try:
            aria = liked_btn.get_attribute("aria-label") or ""
        except Exception:  # noqa: BLE001
            aria = ""
        if "unlike" in aria.lower() or "إلغاء" in aria:
            log.info("instagram: post already liked")
            sleep_jitter(0.2, 0.4)
            return True
        if click_safe(liked_btn):
            sleep_jitter(0.45, 0.8)
            after = find_first(
                page,
                [Spec("css", 'svg[aria-label*="Unlike" i]')]
                + [Spec("css", 'button[aria-label*="Unlike" i]')]
                + [Spec("css", 'svg[aria-label*="إلغاء الإعجاب"]')],
                timeout_ms=5000,
            )
            if after is not None:
                log.info("instagram: like confirmed")
                sleep_jitter(0.25, 0.45)
                return True
            log.info("instagram: like click sent")
            sleep_jitter(0.25, 0.45)
            return True

    # fallback: double tap the post image (Instagram mobile gesture)
    try:
        img = page.locator("article img").first
        img.scroll_into_view_if_needed(timeout=8000)
        box = img.bounding_box()
        if box:
            x = box["x"] + box["width"] / 2
            y = box["y"] + box["height"] / 2
            page.mouse.dblclick(x, y)
            sleep_jitter(1.8, 2.8)
            log.info("instagram: like performed by double tap")
            return True
    except Exception as exc:  # noqa: BLE001
        log.debug("double tap like failed: %s", exc)
    log.warning("instagram: could not like %s", post_url)
    return False
