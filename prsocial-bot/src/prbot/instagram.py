"""Instagram actions: follow a profile, like a post."""
from __future__ import annotations

import re
import time
from typing import Optional

from .locators import Spec, click_safe, dump_dom, find_first, page_text
from .util import get_logger, sleep_jitter

log = get_logger("instagram")

# Instagram renders the follow button with its own label.  The Arabic word
# is "أتابع" and the follower counter shows "... أتابع" as well, so the
# label has to be matched exactly - a loose match clicks the counter.
FOLLOW_LABELS = ["أتابع", "Follow", "متابعة", "تابع", "متابَع"]
UNFOLLOW_LABELS = ["إلغاء المتابعة", "إلغاء المتابعه", "Unfollow", "Following", "تتابع", "متابِع"]
LIKE_LABELS = ["إعجاب", "Like"]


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
  const nodes = Array.from(document.querySelectorAll('button, [role="button"], a[role="button"]'));
  for (const el of nodes) {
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
    """Click the button whose label is exactly one of the given words.

    The label has to match completely: Instagram shows the follower counter
    as "620 أتابع" and a loose match would click the counter instead of
    the follow button.
    """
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
    # Human-like profile inspection matching the video: let profile load,
    # scroll down briefly to view posts, return up, then click Follow.
    sleep_jitter(2.0, 3.2)
    try:
        page.mouse.wheel(0, 320)
        sleep_jitter(0.8, 1.5)
        page.mouse.wheel(0, 260)
        sleep_jitter(0.7, 1.3)
        page.mouse.wheel(0, -580)
    except Exception:  # noqa: BLE001
        pass
    sleep_jitter(1.0, 2.2)

    username = _username_from(page.url) or _username_from(url)
    if _label_present(page, UNFOLLOW_LABELS):
        log.info("instagram: already following %s", username)
        sleep_jitter(1.5, 2.8)
        return True

    if not _click_label(page, FOLLOW_LABELS, timeout_ms=8000):
        # fall back to the looser candidates
        btn = find_first(
            page,
            [Spec("role", "button", name=re.compile(r"^\s*(follow|متابعة|أتابع)", re.I))]
            + [Spec("css", 'button[aria-label*="Follow" i]')]
            + [Spec("css", 'svg[aria-label*="Follow" i]')]
            + [Spec("css", 'a[role="button"][href*="follow"]')]
            + [Spec("css", "span:has-text('Follow')")],
            timeout_sec * 1000,
        )
        if btn is None:
            log.warning("instagram: follow button not found for %s", username)
            return False
        if not click_safe(btn):
            return False

    # wait until the button turns into "unfollow"; Instagram sometimes
    # drops the first click while the page is still hydrating, so the page
    # is reloaded once before giving up
    for attempt in range(2):
        deadline = time.time() + 15
        while time.time() < deadline:
            if _label_present(page, UNFOLLOW_LABELS):
                log.info("instagram: follow confirmed for %s", username)
                # Stay on the profile for a few seconds after following like a real user
                sleep_jitter(2.8, 4.8)
                return True
            page.wait_for_timeout(800)
        if attempt == 0:
            log.info("instagram: reloading %s to check the follow again", username)
            try:
                page.reload(wait_until="domcontentloaded")
                page.wait_for_timeout(4000)
            except Exception as exc:  # noqa: BLE001
                log.debug("reload failed: %s", exc)
                break
            if _label_present(page, UNFOLLOW_LABELS):
                log.info("instagram: follow confirmed for %s", username)
                sleep_jitter(2.5, 4.2)
                return True
            if not _click_label(page, FOLLOW_LABELS, timeout_ms=8000):
                break

    body = page_text(page)
    if any(w.lower() in body.lower() for w in UNFOLLOW_LABELS):
        log.info("instagram: follow confirmed for %s", username)
        sleep_jitter(2.5, 4.2)
        return True
    log.warning("instagram: follow not confirmed for %s", username)
    return False


def like_post(page, post_url: str, timeout_sec: int = 45) -> bool:
    """Open a post URL and like the first post on the page."""
    log.info("instagram: liking %s", post_url)
    page.goto(post_url, wait_until="domcontentloaded")
    sleep_jitter(2.2, 3.4)
    try:
        page.mouse.wheel(0, 180)
        sleep_jitter(0.6, 1.2)
        page.mouse.wheel(0, -180)
    except Exception:  # noqa: BLE001
        pass

    liked_btn = find_first(
        page,
        [Spec("css", 'svg[aria-label*="Unlike" i]')]
        + [Spec("css", 'button[aria-label*="Unlike" i]')]
        + [Spec("css", 'button[aria-label*="Like" i]')]
        + [Spec("css", 'svg[aria-label*="Like" i]')]
        + [Spec("css", 'div[role="button"][aria-label*="Like" i]')],
        timeout_ms=10000,
    )
    if liked_btn is not None:
        try:
            aria = liked_btn.get_attribute("aria-label") or ""
        except Exception:  # noqa: BLE001
            aria = ""
        if "unlike" in aria.lower():
            log.info("instagram: post already liked")
            sleep_jitter(1.5, 2.5)
            return True
        if click_safe(liked_btn):
            sleep_jitter(1.8, 3.0)
            after = find_first(
                page,
                [Spec("css", 'svg[aria-label*="Unlike" i]')]
                + [Spec("css", 'button[aria-label*="Unlike" i]')],
                timeout_ms=6000,
            )
            if after is not None:
                log.info("instagram: like confirmed")
                sleep_jitter(1.5, 2.8)
                return True
            log.info("instagram: like click sent")
            sleep_jitter(1.5, 2.8)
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
            sleep_jitter(2.0, 3.5)
            log.info("instagram: like performed by double tap")
            return True
    except Exception as exc:  # noqa: BLE001
        log.debug("double tap like failed: %s", exc)
    log.warning("instagram: could not like %s", post_url)
    return False
