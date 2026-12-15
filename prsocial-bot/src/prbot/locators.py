"""Resilient element finding: many candidate strategies per logical element.

The pr.social front-end is a JS SPA whose markup we cannot see before login,
so every lookup goes through a candidate list (role/text/css) and the first
visible match wins.  Failures dump the DOM so the candidate list can grow.
"""
from __future__ import annotations

import os
import re
from typing import Any, Iterable, Optional

from .util import get_logger, normalize_space

log = get_logger("locators")

# Arabic + English wording used across pr.social / Instagram surfaces.
WORDS = {
    "start": ["بدء", "ابدأ", "ابدئي", "ابدأ المهمة", "start", "start task", "go"],
    "follow": ["متابعة", "تابع", "follow", "followed", "following"],
    "like": ["إعجاب", "اعجاب", "لايك", "like", "likes", "أعجبني", "اعجبتني"],
    "verifying": ["جار التحقق", "جارٍ التحقق", "جاري التحقق", "verifying", "checking"],
    "completed": ["مهمة مكتملة", "مكتملة", "تم إنجاز", "completed", "complete", "done"],
    "in_progress": ["قيد التنفيذ", "جاري التنفيذ", "in progress", "started"],
    "free_task": ["مهمة مجانية", "مجاني", "free task", "free"],
    "paid_task": ["مهمة مدفوعة", "مدفوع", "paid task", "paid"],
    "broken_link": ["الرابط لا يعمل", "رابط لا يعمل", "link does not work", "report link"],
    "cancel_task": ["إلغاء المهمة", "الغاء المهمة", "cancel task", "cancel"],
    "login": ["تسجيل الدخول", "دخول", "log in", "login", "sign in", "continue", "متابعة"],
    "username": ["اسم المستخدم", "اليوزر", "username", "user name", "phone", "email", "البريد"],
    "password": ["كلمة المرور", "الباسورد", "password"],
    "two_factor": ["رمز التحقق", "كود التحقق", "2FA", "two-factor", "verification code",
                   "رمز من تطبيق المصادقة", "authentication code", "code"],
    "followers": ["متابع", "متابعون", "followers"],
}


class Spec:
    """One way to locate an element."""

    def __init__(self, kind: str, value: str, **kwargs: Any):
        self.kind = kind
        self.value = value
        self.kwargs = kwargs

    def locator(self, page):
        if self.kind == "text":
            return page.get_by_text(self.value, exact=False)
        if self.kind == "text_exact":
            return page.get_by_text(self.value, exact=True)
        if self.kind == "role":
            return page.get_by_role(self.value, **self.kwargs)
        if self.kind == "label":
            return page.get_by_label(self.value, exact=False)
        if self.kind == "placeholder":
            return page.get_by_placeholder(self.value, exact=False)
        if self.kind == "css":
            return page.locator(self.value)
        if self.kind == "testid":
            return page.get_by_test_id(self.value)
        if self.kind == "title":
            return page.get_by_title(self.value, exact=False)
        if self.kind == "alt":
            return page.get_by_alt_text(self.value, exact=False)
        raise ValueError("unknown spec kind: %s" % self.kind)


def specs_for(key: str, extra: Iterable[Spec] = ()) -> list[Spec]:
    """Build candidate specs for a logical element from the WORD table."""
    words = WORDS.get(key, [])
    out: list[Spec] = list(extra)
    for word in words:
        out.append(Spec("text", word))
        out.append(Spec("role", "button", name=re.compile(re.escape(word), re.I)))
    return out


def find_first(page, specs: list[Spec], timeout_ms: int = 8000, required: bool = False):
    """Return the first visible locator that matches, else None."""
    if not specs:
        return None
    deadline = timeout_ms
    per = max(700, int(deadline / max(1, len(specs))))
    for spec in specs:
        try:
            loc = spec.locator(page)
            visible_loc = loc.locator("visible=true")
            if visible_loc.count():
                candidate = visible_loc.first
                candidate.wait_for(state="visible", timeout=per)
                return candidate
            candidate = loc.first
            candidate.wait_for(state="visible", timeout=per)
            return candidate
        except Exception:  # noqa: BLE001
            continue
    if required:
        raise LookupError("no visible element for %d candidate specs" % len(specs))
    return None


def find_all(page, specs: list[Spec], timeout_ms: int = 5000) -> list[Any]:
    """Return every distinct visible match for the given specs (first spec wins)."""
    if not specs:
        return []
    per = max(500, int(timeout_ms / max(1, len(specs))))
    for spec in specs:
        try:
            loc = spec.locator(page)
            loc.first.wait_for(state="visible", timeout=per)
            count = min(loc.count(), 50)
            out = []
            for i in range(count):
                item = loc.nth(i)
                if item.is_visible():
                    out.append(item)
            if out:
                return out
        except Exception:  # noqa: BLE001
            continue
    return []


def _human_move(locator) -> None:
    """Move the pointer smoothly toward the target element like a human hand."""
    try:
        box = locator.bounding_box()
        if not box or box["width"] <= 0 or box["height"] <= 0:
            return
        import random
        import time

        # Pick a point slightly inside the button/card instead of exact center every time
        tx = box["x"] + box["width"] * random.uniform(0.32, 0.68)
        ty = box["y"] + box["height"] * random.uniform(0.32, 0.68)
        locator.page.mouse.move(tx, ty, steps=random.randint(6, 13))
        time.sleep(random.uniform(0.08, 0.22))
    except Exception:  # noqa: BLE001
        pass


def _scroll_center(locator, timeout_ms: int = 8000) -> None:
    """Scroll element to viewport center so sticky headers/footers do not cover it."""
    try:
        locator.evaluate("el => el.scrollIntoView({block: 'center', inline: 'nearest'})")
        return
    except Exception:  # noqa: BLE001
        pass
    try:
        locator.scroll_into_view_if_needed(timeout=timeout_ms)
    except Exception:  # noqa: BLE001
        pass


def click_safe(locator, timeout_ms: int = 8000) -> bool:
    """Click an element, tolerating overlays and detached nodes."""
    if locator is None:
        return False
    _scroll_center(locator, timeout_ms=timeout_ms)
    _human_move(locator)
    for attempt in range(3):
        try:
            locator.click(timeout=timeout_ms, force=False)
            return True
        except Exception as exc:  # noqa: BLE001
            if attempt == 2:
                log.debug("click failed: %s", exc)
                return False
            try:
                locator.click(timeout=3000, force=True)
                return True
            except Exception:  # noqa: BLE001
                continue
    return False


def click_once(locator, timeout_ms: int = 8000) -> bool:
    """Click the element exactly once.

    Some buttons disappear the moment they are pressed - the platform swaps
    the whole panel.  Playwright then reports "element is not attached" even
    though the click went through, and a retry would press the button twice.
    That matters for the "verify my follow" button: the platform counts
    every check.
    """
    if locator is None:
        return False
    _scroll_center(locator, timeout_ms=timeout_ms)
    _human_move(locator)
    try:
        locator.click(timeout=timeout_ms, no_wait_after=True)
        return True
    except Exception as exc:  # noqa: BLE001
        text = str(exc).lower()
        gone = ("detached" in text or "not attached" in text or "no longer" in text
                or "element is not" in text or "intercepts pointer" in text
                or "target closed" in text)
        if gone:
            return True
        log.debug("single click failed: %s", exc)
        return False


def page_text(page) -> str:
    try:
        return normalize_space(page.inner_text("body"))
    except Exception:  # noqa: BLE001
        return ""


def dump_dom(page, state_dir: str, name: str) -> str:
    """Persist the current DOM + screenshot for offline analysis."""
    out_dir = os.path.join(state_dir, "debug")
    os.makedirs(out_dir, exist_ok=True)
    safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", name)[:60]
    html_path = os.path.join(out_dir, "%s.html" % safe)
    try:
        with open(html_path, "w", encoding="utf-8") as fh:
            fh.write(page.content())
    except Exception:  # noqa: BLE001
        html_path = ""
    try:
        page.screenshot(path=os.path.join(out_dir, "%s.png" % safe), full_page=True)
    except Exception:  # noqa: BLE001
        pass
    log.warning("dumped DOM to %s", html_path)
    return html_path
