"""Login flows for pr.social and Instagram (2FA aware)."""
from __future__ import annotations

import os
import re
import time
from typing import Optional

from .locators import Spec, click_safe, dump_dom, find_first, page_text
from .notify import Notifier
from .turnstile import solve_turnstile
from .util import get_logger, read_code_file, totp_now

log = get_logger("auth")

PR_EMAIL = Spec("css", '.signin [data-f="email"]')
PR_PASS = Spec("css", '.signin [data-f="pass"]')
PR_CODE = Spec("css", '.signin [data-f="code"]')

# Instagram no longer ships #username / #password ids - match the real attributes
# instead (name=email, autocomplete="username webauthn", name=pass).
IG_USER_SPECS = [
    Spec("css", "#username"),
    Spec("css", "input[name=\"email\"]"),
    Spec("css", "input[autocomplete^=\"username\"]"),
    Spec("css", "input[name=\"username\"]"),
    Spec("css", "input[type=\"text\"]"),
]
IG_PASS_SPECS = [
    Spec("css", "#password"),
    Spec("css", "input[name=\"pass\"]"),
    Spec("css", "input[type=\"password\"]"),
    Spec("css", "input[autocomplete=\"current-password\"]"),
]


def _fill(page, spec: Spec, value: str, timeout_ms: int = 12000) -> bool:
    loc = find_first(page, [spec], timeout_ms=timeout_ms)
    if loc is None:
        return False
    try:
        loc.click(timeout=4000)
    except Exception:  # noqa: BLE001
        pass
    try:
        loc.fill(value, timeout=6000)
        return True
    except Exception:  # noqa: BLE001
        try:
            loc.type(value, delay=25, timeout=6000)
            return True
        except Exception:  # noqa: BLE001
            return False


def _fill_any(page, specs: list[Spec], value: str, timeout_ms: int = 12000) -> bool:
    """Try every candidate selector until one field accepts the value."""
    for spec in specs:
        if _fill(page, spec, value, timeout_ms=min(timeout_ms, 6000)):
            return True
    return False


def _submit(page, words: list[str]) -> bool:
    specs = [Spec("role", "button", name=re.compile(w, re.I)) for w in words]
    specs += [Spec("css", "button[type=submit]"), Spec("css", ".btn-p"), Spec("css", "button")]
    btn = find_first(page, specs, timeout_ms=8000)
    if btn is not None and click_safe(btn):
        return True
    # fallback: press Enter in the last filled field
    try:
        page.keyboard.press("Enter")
        return True
    except Exception:  # noqa: BLE001
        return False


def _robot_button(page):
    """The "I am not a robot" control that PR.SOCIAL puts above the login button."""
    return find_first(
        page,
        [
            Spec("css", "button.si-robot"),
            Spec("css", '[data-go="si-robot"]'),
            Spec("text", "أنا لست روبوتًا"),
            Spec("text", "I am not a robot"),
        ],
        timeout_ms=8000,
    )


def _robot_passed(page) -> bool:
    # True when the anti-bot widget produced a token or left the ask state.
    try:
        token = page.eval_on_selector('input[name="cf-turnstile-response"]', 'el => el.value')
        if token:
            return True
    except Exception:
        pass
    try:
        loc = page.locator("button.si-robot").first
        if loc.count():
            cls = (loc.get_attribute("class") or "")
            return bool(cls) and "ask" not in cls
    except Exception:
        pass
    return False


def _solve_robot(page, timeout_sec: int = 45) -> bool:
    # Pass the anti-bot check (Cloudflare Turnstile) before submitting.
    btn = _robot_button(page)
    if btn is None:
        return True
    click_safe(btn)
    page.wait_for_timeout(1500)
    deadline = time.time() + timeout_sec
    while time.time() < deadline:
        for frame in page.frames:
            if "challenges.cloudflare.com" not in (frame.url or ""):
                continue
            for sel in ('input[type="checkbox"]', "label.ctp-checkbox-label", ".cb-lb", "#challenge-stage"):
                try:
                    loc = frame.locator(sel).first
                    if loc.count() and loc.is_visible():
                        loc.click(timeout=4000)
                        break
                except Exception:
                    continue
        if _robot_passed(page):
            log.info("robot check passed")
            return True
        page.wait_for_timeout(1200)
    # screenshot driven solver: find the orange logo, click the checkbox next to it
    if solve_turnstile(page):
        page.wait_for_timeout(1500)
        if _robot_passed(page):
            log.info("robot check passed by the screenshot solver")
            return True
    log.warning("robot check not confirmed")
    return False


def _two_factor_code(cfg, notifier: Notifier, state_dir: str, who: str) -> str:
    """Return a 6-digit code from TOTP secret or from the manual code file."""
    secret = ""
    for path in ("prsocial.totp_secret", "instagram.totp_secret"):
        secret = cfg.get(path, "") or ""
        if secret:
            break
    if secret:
        log.info("%s: using TOTP secret", who)
        return totp_now(secret)
    code_file = os.path.join(state_dir, "code.txt")
    notifier.send(
        "%s: enter the 6-digit login code. Write it to %s (the bot waits for it)."
        % (who, code_file)
    )
    log.info("%s: waiting for manual code in %s", who, code_file)
    return read_code_file(code_file, timeout_sec=600, poll=3.0)


def _fill_code(page, code: str) -> bool:
    loc = find_first(page, [PR_CODE], timeout_ms=6000)
    if loc is None:
        loc = find_first(
            page,
            [
                Spec("css", 'input[autocomplete="one-time-code"]'),
                Spec("css", 'input[inputmode="numeric"]'),
                Spec("css", 'input[name*="code" i]'),
            ],
            timeout_ms=6000,
        )
    if loc is None:
        return False
    try:
        loc.fill(code, timeout=6000)
    except Exception:  # noqa: BLE001
        try:
            loc.type(code, delay=40, timeout=6000)
        except Exception:  # noqa: BLE001
            return False
    return True


def _pick_2fa_method(page, want_totp: bool) -> None:
    """Choose Telegram code vs authenticator app when both are offered."""
    labels = ["Use the authenticator app", "تطبيق المصادقة", "Authenticator", "app"]
    if not want_totp:
        return
    btn = find_first(
        page,
        [Spec("role", "button", name=re.compile(l, re.I)) for l in labels]
        + [Spec("text", l) for l in labels],
        timeout_ms=5000,
    )
    if btn is not None:
        click_safe(btn)
        time.sleep(1.0)


def login_prsocial(page, ctx, notifier: Notifier, state_dir: str) -> bool:
    """Sign in to pr.social (email/name + password, optional 2FA)."""
    base = ctx.get("prsocial.base_url", "https://pr.social").rstrip("/")
    login_path = ctx.get("prsocial.login_path", "/login")
    username = ctx.get("prsocial.username", "")
    password = ctx.get("prsocial.password", "")
    # fast path: an imported session cookie may already be valid
    try:
        page.goto(base + "/dashboard", wait_until="domcontentloaded")
        page.wait_for_timeout(1800)
        if "/login" not in page.url:
            log.info("pr.social: existing session is valid")
            return True
    except Exception:  # noqa: BLE001
        pass
    log.info("pr.social: opening %s%s", base, login_path)
    page.goto(base + login_path, wait_until="domcontentloaded")
    page.wait_for_timeout(1500)

    if "password" in page.url or "login" in page.url:
        if not _fill(page, PR_EMAIL, username) and not _fill(
            page, Spec("css", 'input[autocomplete="username"]'), username
        ):
            log.error("pr.social: login field not found")
            dump_dom(page, state_dir, "prsocial_login_no_field")
            return False
        _fill(page, PR_PASS, password)
        _solve_robot(page)
        _submit(page, ["Sign in", "تسجيل الدخول", "دخول", "Log in"])
        page.wait_for_timeout(2500)
        if "/login" in page.url:
            _solve_robot(page)
            _submit(page, ["Sign in", "تسجيل الدخول", "دخول", "Log in"])

    deadline = time.time() + 45
    while time.time() < deadline:
        url = page.url
        if "/login" not in url and "/signin" not in url:
            log.info("pr.social: signed in")
            return True
        code_loc = find_first(page, [PR_CODE], timeout_ms=1500)
        if code_loc is not None:
            _pick_2fa_method(page, bool(ctx.get("prsocial.totp_secret")))
            code = _two_factor_code(ctx, notifier, state_dir, "pr.social")
            _fill_code(page, code)
            _submit(page, ["Verify", "تأكيد", "تحقق", "Continue", "متابعة"])
            time.sleep(3)
            continue
        time.sleep(1.5)

    body = page_text(page)
    if re.search(r"(captcha|robot|CHECK_NEEDED|لست روبوت|تحقق من أنك)", body, re.I):
        log.error(
            "pr.social: blocked by the Cloudflare check (datacenter IP). "
            "Use browser.proxy (residential) or import state/cookies.json - see README section 10"
        )
        notifier.send(
            "pr.social login blocked by Cloudflare: use a residential proxy "
            "(browser.proxy) or import state/cookies.json"
        )
    else:
        log.error("pr.social: login did not complete (url=%s)", page.url)
    dump_dom(page, state_dir, "prsocial_login_failed")
    notifier.send("pr.social login failed. Check %s" % os.path.join(state_dir, "debug"))
    return False


def _instagram_logged_in(page, timeout_sec: int = 30) -> bool:
    """Detect a live Instagram session.

    Instagram serves the feed to logged out visitors too, so the session is
    detected by the absence of a login form plus navigation elements (text or
    icon aria-labels) or feed markers that only a signed-in account gets.
    """
    markers = [
        "الصفحة الرئيسية", "الإشعارات", "منشور جديد", "تعديل الملف الشخصي",
        "الاقتراحات", "عرض الكل", "قصتك", "رسائل",
        "your feed", "notifications", "new post", "edit profile",
        "feed", "home", "reels", "messages", "explore",
    ]
    nav_selectors = (
        "a[href='/direct/inbox/'], a[href*='/direct/'], a[href='/explore/'], "
        "a[href='/reels/'], svg[aria-label='الصفحة الرئيسية'], svg[aria-label='Home'], "
        "svg[aria-label='الإشعارات'], svg[aria-label='Notifications'], "
        "svg[aria-label='منشور جديد'], svg[aria-label='New post']"
    )
    deadline = time.time() + timeout_sec
    while time.time() < deadline:
        url = (page.url or "").lower()
        if "/accounts/login" in url or "/challenge" in url or "auth_platform" in url:
            return False
        try:
            body = page_text(page).lower()
        except Exception:  # noqa: BLE001
            body = ""
        try:
            has_form = page.locator(
                "input[name='email'], input[name='password'], input[name='pass'], input#username"
            ).count() > 0
        except Exception:  # noqa: BLE001
            has_form = False
        if has_form:
            return False
        try:
            if page.locator(nav_selectors).count() > 0:
                return True
        except Exception:  # noqa: BLE001
            pass
        if any(marker in body for marker in markers):
            return True
        try:
            cookies = page.context.cookies("https://www.instagram.com")
            names = {c.get("name"): c.get("value") for c in cookies if c.get("value")}
            if names.get("sessionid") and names.get("ds_user_id") and body:
                return True
        except Exception:  # noqa: BLE001
            pass
        page.wait_for_timeout(1500)
    return False


def _dismiss_ig_cookies(page) -> None:
    for pat in (
        r"السماح بكل ملفات",
        r"Allow all cookies",
        r"Accept all",
        r"Decline optional cookies",
        r"رفض ملفات تعريف الارتباط",
    ):
        try:
            btn = page.get_by_role("button", name=re.compile(pat, re.I)).first
            if btn.count() and btn.is_visible():
                click_safe(btn, timeout_ms=3000)
                page.wait_for_timeout(1200)
                return
        except Exception:  # noqa: BLE001
            continue


def _dismiss_ig_save_info(page) -> None:
    for pat in (r"^\s*(Not now|ليس الآن)\s*$",):
        try:
            btn = page.locator("button, [role='button']").filter(has_text=re.compile(pat, re.I)).first
            if btn.count() and btn.is_visible():
                click_safe(btn, timeout_ms=3000)
                page.wait_for_timeout(1000)
                return
        except Exception:  # noqa: BLE001
            continue


def login_instagram(page, ctx, notifier: Notifier, state_dir: str) -> bool:
    """Sign in to Instagram (username + password, optional 2FA / checkpoint)."""
    base = ctx.get("instagram.base_url", "https://www.instagram.com").rstrip("/")
    username = ctx.get("instagram.username", "")
    password = ctx.get("instagram.password", "")
    log.info("instagram: opening %s", base)
    page.goto(base + "/", wait_until="domcontentloaded")
    page.wait_for_timeout(2500)
    _dismiss_ig_cookies(page)

    if _instagram_logged_in(page):
        log.info("instagram: existing session is still valid")
        return True

    if not username or not password:
        # without credentials the bot cannot sign in again - it only waits
        # for a fresh session cookie, so it must not waste time on the form
        log.error(
            "instagram: the session expired and no credentials are configured. "
            "Import a fresh session (prbot export-cookies) or set "
            "instagram.username / instagram.password in the config"
        )
        notifier.send(
            "Instagram session expired. Import a fresh session or set the "
            "Instagram password in the config - the bot keeps waiting."
        )
        return False

    page.goto(base + "/accounts/login/", wait_until="domcontentloaded")
    page.wait_for_timeout(2000)
    _dismiss_ig_cookies(page)

    if not _fill_any(page, IG_USER_SPECS, username):
        log.error("instagram: username field not found")
        dump_dom(page, state_dir, "ig_login_no_field")
        return False
    _fill_any(page, IG_PASS_SPECS, password)
    page.wait_for_timeout(600)
    exact_btn = page.locator("button, [role='button']").filter(
        has_text=re.compile(r"^\s*(Log in|تسجيل الدخول|دخول)\s*$", re.I)
    ).first
    if exact_btn.count() and exact_btn.is_visible():
        click_safe(exact_btn, timeout_ms=5000)
    else:
        _submit(page, ["^Log in$", "^تسجيل الدخول$", "^دخول$"])

    deadline = time.time() + 90
    while time.time() < deadline:
        _dismiss_ig_save_info(page)
        if _instagram_logged_in(page, timeout_sec=5):
            log.info("instagram: signed in")
            return True
        if "recaptcha" in (page.url or "").lower() or "auth_platform" in (page.url or "").lower():
            log.error(
                "instagram: asked for a captcha (url=%s). The datacenter IP is the "
                "problem - use a residential proxy (browser.proxy) or import a "
                "session that was made from a normal network", page.url
            )
            notifier.send(
                "Instagram asked for a captcha on this server. Import a session "
                "cookie from a normal browser, or use a residential proxy."
            )
            dump_dom(page, state_dir, "ig_captcha")
            return False
        body = page_text(page).lower()
        if any(w in body for w in (
            "معلومات تسجيل الدخول التي أدخلتها غير صحيحة",
            "password was incorrect",
            "doesn't belong to an account",
            "لا ينتمي إلى حساب",
        )):
            log.error("instagram: username or password was rejected by Instagram")
            dump_dom(page, state_dir, "ig_bad_credentials")
            notifier.send("Instagram rejected the username/password. Check credentials.")
            return False
        checkpoint_words = [
            "confirm it", "confirm it's you", "suspicious", "checkpoint",
            "رمز التحقق", "أدخل الرمز", "رمز أرسلناه", "تأكيد هويتك",
        ]
        code_hint = any(w in body for w in ["verification code", "6-digit", "code we sent", "رمز من 6", "رمز التحقق"])
        if code_hint or any(w in body for w in checkpoint_words):
            log.info("instagram: verification step detected")
            secret = ctx.get("instagram.totp_secret", "")
            code = (
                totp_now(secret)
                if secret
                else _two_factor_code(ctx, notifier, state_dir, "instagram")
            )
            if not _fill_code(page, code):
                # checkpoint may ask for the code sent by SMS/email
                notifier.send(
                    "instagram needs a verification code. Put it in %s"
                    % os.path.join(state_dir, "code.txt")
                )
                code = read_code_file(
                    os.path.join(state_dir, "code.txt"), timeout_sec=600, poll=3.0
                )
                _fill_code(page, code)
            _submit(page, ["Continue", "Confirm", "Verify", "متابعة", "تأكيد"])
            time.sleep(4)
            continue
        time.sleep(2)

    log.error("instagram: login did not complete (url=%s)", page.url)
    dump_dom(page, state_dir, "ig_login_failed")
    notifier.send("Instagram login failed. Check %s" % os.path.join(state_dir, "debug"))
    return False
