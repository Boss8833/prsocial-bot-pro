"""Instagram actions: follow a profile, like a post."""
from __future__ import annotations

import re
import time
from typing import Optional

from .locators import Spec, click_safe, dump_dom, find_first, page_text
from .util import get_logger, sleep_jitter

log = get_logger("instagram")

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
                page.wait_for_timeout(600)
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
  const squash = (s) => (s || '').replace(/\s+/g, ' ').trim();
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


def follow(page, url: str, base_url: str, timeout_sec: int = 45) -> bool:
    """Open a profile and press Follow. Returns True when follow is in place."""
    if not url:
        return False
    if not url.startswith("http"):
        url = "%s/%s/" % (base_url.rstrip("/"), url.strip("/@"))
    log.info("instagram: following %s", url)
    page.goto(url, wait_until="domcontentloaded")
    sleep_jitter(1.8, 2.8)
    _dismiss_popups(page)

    username = _username_from(page.url) or _username_from(url)
    # Wait for Instagram's React profile header to hydrate (crucial on low-CPU containers)
    hydrate_deadline = time.time() + min(18, max(8, int(timeout_sec * 0.45)))
    while time.time() < hydrate_deadline:
        cur_url = (page.url or "").lower()
        if "/accounts/login" in cur_url or "/challenge" in cur_url:
            log.warning("instagram: session redirected to login/challenge (%s)", page.url)
            return False
        if _label_present(page, UNFOLLOW_LABELS) or _label_present(page, FOLLOW_LABELS):
            break
        body_now = page_text(page)
        if any(p in body_now.lower() for p in (
            "page isn't available",
            "sorry, this page isn't available",
            "هذه الصفحة غير متوفرة",
            "الصفحة غير متوفرة",
            "عذرًا، هذه الصفحة غير متوفرة",
        )):
            log.warning("instagram: profile unavailable for %s", username)
            return False
        _dismiss_popups(page)
        page.wait_for_timeout(800)

    try:
        page.mouse.wheel(0, 260)
        sleep_jitter(0.4, 0.8)
        page.mouse.wheel(0, -260)
    except Exception:  # noqa: BLE001
        pass

    if _label_present(page, UNFOLLOW_LABELS):
        log.info("instagram: already following %s", username)
        sleep_jitter(0.8, 1.3)
        return True

    if not _click_label(page, FOLLOW_LABELS, timeout_ms=8000):
        # fall back to the looser candidates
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
            log.warning("instagram: follow button not found for %s (url=%s)", username, page.url)
            return False
        if not click_safe(btn):
            return False

    # Wait until the button turns into "Following / أتابع / أتابعه"; Instagram sometimes
    # drops the first click while hydrating, so reload once before giving up.
    for attempt in range(2):
        deadline = time.time() + 14
        while time.time() < deadline:
            if _label_present(page, UNFOLLOW_LABELS):
                log.info("instagram: follow confirmed for %s", username)
                sleep_jitter(1.0, 1.8)
                return True
            page.wait_for_timeout(700)
        if attempt == 0:
            log.info("instagram: reloading %s to check the follow again", username)
            try:
                page.reload(wait_until="domcontentloaded")
                page.wait_for_timeout(2500)
                _dismiss_popups(page)
            except Exception as exc:  # noqa: BLE001
                log.debug("reload failed: %s", exc)
                break
            if _label_present(page, UNFOLLOW_LABELS):
                log.info("instagram: follow confirmed for %s", username)
                sleep_jitter(1.0, 1.6)
                return True
            if not _click_label(page, FOLLOW_LABELS, timeout_ms=8000):
                break

    body = page_text(page)
    if any(w.lower() in body.lower() for w in ("أتابعه", "أتابع", "تتابعه", "Following", "Requested", "إلغاء المتابعة")):
        log.info("instagram: follow confirmed for %s", username)
        sleep_jitter(1.0, 1.6)
        return True
    log.warning("instagram: follow not confirmed for %s", username)
    return False


def like_post(page, post_url: str, timeout_sec: int = 45) -> bool:
    """Open a post URL and like the first post on the page."""
    log.info("instagram: liking %s", post_url)
    page.goto(post_url, wait_until="domcontentloaded")
    sleep_jitter(2.0, 3.0)
    _dismiss_popups(page)
    try:
        page.mouse.wheel(0, 180)
        sleep_jitter(0.5, 1.0)
        page.mouse.wheel(0, -180)
    except Exception:  # noqa: BLE001
        pass

    liked_btn = find_first(
        page,
        [Spec("css", 'svg[aria-label*="Unlike" i]')]
        + [Spec("css", 'button[aria-label*="Unlike" i]')]
        + [Spec("css", 'svg[aria-label*="إلغاء الإعجاب"]')]
        + [Spec("css", 'button[aria-label*="Like" i]')]
        + [Spec("css", 'svg[aria-label*="Like" i]')]
        + [Spec("css", 'div[role="button"][aria-label*="Like" i]')]
        + [Spec("css", 'svg[aria-label*="إعجاب"], svg[aria-label*="أعجبني"]')]
        + [Spec("css", 'button[aria-label*="إعجاب"], button[aria-label*="أعجبني"]')],
        timeout_ms=14000,
    )
    if liked_btn is not None:
        try:
            aria = liked_btn.get_attribute("aria-label") or ""
        except Exception:  # noqa: BLE001
            aria = ""
        if "unlike" in aria.lower() or "إلغاء" in aria:
            log.info("instagram: post already liked")
            sleep_jitter(1.2, 2.0)
            return True
        if click_safe(liked_btn):
            sleep_jitter(1.5, 2.5)
            after = find_first(
                page,
                [Spec("css", 'svg[aria-label*="Unlike" i]')]
                + [Spec("css", 'button[aria-label*="Unlike" i]')]
                + [Spec("css", 'svg[aria-label*="إلغاء الإعجاب"]')],
                timeout_ms=6000,
            )
            if after is not None:
                log.info("instagram: like confirmed")
                sleep_jitter(1.2, 2.2)
                return True
            log.info("instagram: like click sent")
            sleep_jitter(1.2, 2.2)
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
