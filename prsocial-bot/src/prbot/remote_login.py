"""Interactive remote Chromium login helper controlled over NDJSON stdin/stdout.

Lets the user sign in directly inside PR.SOCIAL and Instagram using the bot's
persistent Chromium profile (`state/browser`) and saves cookies immediately to
`state/cookies.json` + `state/instagram.sessionid`.
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import signal
import sys
from typing import Any

from .auth import _dismiss_ig_cookies, _robot_button, _robot_passed, _submit
from .browser import (
    CHROMIUM_CANDIDATES,
    DEFAULT_UA,
    _clear_stale_lock,
    _pick_first_existing,
    find_chromium,
    proxy_options,
    save_cookies,
    seed_cookies,
)
from .config import load_config
from .locators import click_safe
from .turnstile import solve_turnstile

VIEWPORT_W = 800
VIEWPORT_H = 560
ALLOWED_KEYS = frozenset({"Enter", "Backspace", "Tab", "Escape", "ArrowDown", "ArrowUp", "Delete"})


def _emit(payload: dict[str, Any]) -> None:
    try:
        sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
        sys.stdout.flush()
    except BrokenPipeError:
        pass


def _cookie_flags(context) -> dict[str, Any]:
    try:
        cookies = context.cookies()
    except Exception:  # noqa: BLE001
        cookies = []
    ignored_pr = {"cf_clearance", "__cf_bm", "XSRF-TOKEN", "__cfruid", "_cfuvid"}
    has_pr = any(
        "pr.social" in str(c.get("domain") or "")
        and bool(c.get("value"))
        and (str(c.get("name") or "") == "token" or str(c.get("name") or "") not in ignored_pr)
        for c in cookies
    )
    has_ig = any(
        str(c.get("name") or "") == "sessionid"
        and "instagram" in str(c.get("domain") or "")
        and bool(c.get("value"))
        for c in cookies
    )
    return {
        "cookieCount": len(cookies),
        "hasPrSocial": has_pr,
        "hasInstagramSession": has_ig,
    }


def _inspect_inputs(page) -> dict[str, Any]:
    try:
        data = page.evaluate(
            """() => {
              const isVisible = (el) => {
                if (!el) return false;
                const st = window.getComputedStyle(el);
                if (st.display === 'none' || st.visibility === 'hidden' || st.opacity === '0') return false;
                const r = el.getBoundingClientRect();
                return r.width > 12 && r.height > 12;
              };
              const kindOf = (el) => {
                const tag = (el.tagName || '').toLowerCase();
                if (tag === 'textarea' || el.isContentEditable) return 'text';
                const t = (el.getAttribute('type') || 'text').toLowerCase();
                if (t === 'password') return 'password';
                if (t === 'email') return 'email';
                return 'text';
              };
              const nodes = Array.from(document.querySelectorAll(
                'input:not([type=hidden]):not([type=checkbox]):not([type=radio]):not([type=submit]):not([type=button]):not([type=file]), textarea, [contenteditable="true"]'
              ));
              const inputRects = [];
              for (const el of nodes) {
                if (!isVisible(el)) continue;
                const r = el.getBoundingClientRect();
                inputRects.push({
                  x: Math.round(r.left),
                  y: Math.round(r.top),
                  w: Math.round(r.width),
                  h: Math.round(r.height),
                  type: kindOf(el),
                });
                if (inputRects.length >= 12) break;
              }
              const active = document.activeElement;
              const nonTextTypes = new Set(['hidden', 'checkbox', 'radio', 'submit', 'button', 'file']);
              let focusedInput = false;
              let focusedInputType = '';
              let focusedInputLabel = '';
              if (active && active !== document.body) {
                const tag = (active.tagName || '').toLowerCase();
                const t = (active.getAttribute && (active.getAttribute('type') || 'text').toLowerCase()) || 'text';
                if ((tag === 'input' && !nonTextTypes.has(t)) || tag === 'textarea' || active.isContentEditable) {
                  focusedInput = true;
                  focusedInputType = kindOf(active);
                  focusedInputLabel = String(
                    active.getAttribute('placeholder') ||
                    active.getAttribute('aria-label') ||
                    active.getAttribute('name') ||
                    ''
                  ).slice(0, 80);
                }
              }
              return { inputRects, focusedInput, focusedInputType, focusedInputLabel };
            }"""
        )
        if isinstance(data, dict):
            return data
    except Exception:  # noqa: BLE001
        pass
    return {
        "inputRects": [],
        "focusedInput": False,
        "focusedInputType": "",
        "focusedInputLabel": "",
    }


def _snap_payload(page, context) -> dict[str, Any]:
    raw = page.screenshot(type="jpeg", quality=50, full_page=False, animations="disabled")
    flags = _cookie_flags(context)
    inputs_meta = _inspect_inputs(page)
    return {
        "ok": True,
        "image": "data:image/jpeg;base64," + base64.b64encode(raw).decode("ascii"),
        "url": str(getattr(page, "url", "") or ""),
        "width": VIEWPORT_W,
        "height": VIEWPORT_H,
        **flags,
        **inputs_meta,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Interactive remote browser login daemon")
    parser.add_argument("--config", required=True, help="Path to config.json")
    parser.add_argument("--target", default="prsocial", help="Initial site: prsocial or instagram")
    args = parser.parse_args(argv)

    cfg = load_config(args.config)
    state_dir = cfg.state_dir
    profile_dir = cfg.session_dir("browser")
    cookies_file = str(cfg.get("browser.cookies_file") or os.path.join(state_dir, "cookies.json"))
    pr_base = str(cfg.get("prsocial.base_url", "https://pr.social")).rstrip("/")
    pr_login = str(cfg.get("prsocial.login_path", "/login"))
    ig_base = str(cfg.get("instagram.base_url", "https://www.instagram.com")).rstrip("/")

    os.environ.setdefault("NODE_OPTIONS", "--max-old-space-size=64")
    from playwright.sync_api import sync_playwright

    def _harden_remote(ctx) -> None:
        try:
            ctx.add_init_script(
                "Object.defineProperty(navigator, 'webdriver', {get: () => undefined});"
            )
        except Exception:  # noqa: BLE001
            pass

    bcfg = cfg.get("browser", {}) or {}
    full_chrome = bcfg.get("executable_path") or _pick_first_existing(CHROMIUM_CANDIDATES)
    fallback_chrome = find_chromium(headless=True)
    common_args = [
        "--no-sandbox",
        "--disable-dev-shm-usage",
        "--disable-extensions",
        "--disable-background-networking",
        "--disable-sync",
        "--disable-default-apps",
        "--mute-audio",
        "--disable-features=Translate,BackForwardCache,MediaRouter,OptimizationHints,AudioServiceOutOfProcess",
        "--js-flags=--max-old-space-size=160",
        "--disable-blink-features=AutomationControlled",
        "--disable-background-timer-throttling",
        "--disable-backgrounding-occluded-windows",
        "--disable-renderer-backgrounding",
        "--no-first-run",
        "--no-default-browser-check",
        "--password-store=basic",
        "--no-zygote",
    ]
    webgl_args = [
        "--headless=new",
        "--enable-webgl",
        "--use-gl=angle",
        "--use-angle=swiftshader",
        "--enable-unsafe-swiftshader",
    ]

    _clear_stale_lock(profile_dir)
    pw = sync_playwright().start()
    launch_kwargs = dict(
        user_data_dir=profile_dir,
        headless=True,
        viewport={"width": VIEWPORT_W, "height": VIEWPORT_H},
        user_agent=bcfg.get("user_agent") or DEFAULT_UA,
        locale=bcfg.get("locale") or "ar",
        timezone_id=bcfg.get("timezone") or "Africa/Cairo",
        proxy=proxy_options(bcfg.get("proxy", "")),
        ignore_https_errors=True,
    )
    try:
        if full_chrome:
            context = pw.chromium.launch_persistent_context(
                executable_path=full_chrome,
                args=common_args + webgl_args,
                **launch_kwargs,
            )
        else:
            raise RuntimeError("full chrome not found")
    except Exception:  # noqa: BLE001
        _clear_stale_lock(profile_dir)
        context = pw.chromium.launch_persistent_context(
            executable_path=fallback_chrome,
            args=common_args + ["--disable-gpu", "--disable-software-rasterizer"],
            **launch_kwargs,
        )
    context.set_default_timeout(20000)
    _harden_remote(context)

    def _remote_route(route):
        req = route.request
        rtype = req.resource_type
        url = (req.url or "").lower()
        if rtype in ("media", "texttrack", "manifest"):
            return route.abort()
        if any(
            t in url
            for t in (
                "googletagmanager.com",
                "google-analytics.com",
                "doubleclick.net",
                "connect.facebook.net/signals",
                "facebook.com/tr/",
                "logging_client_events",
                "instagram.com/logging/",
                "graph.instagram.com/logging",
                "sentry.io",
                "/ajax/bz",
                "/falco",
            )
        ):
            return route.abort()
        return route.continue_()

    try:
        context.route("**/*", _remote_route)
    except Exception:  # noqa: BLE001
        pass

    seed_cookies(context, cookies_file, mode=str(bcfg.get("seed_mode") or "missing_only"))

    page = context.pages[0] if context.pages else context.new_page()
    for extra in list(context.pages):
        if extra != page:
            try:
                extra.close()
            except Exception:  # noqa: BLE001
                pass

    def _active_page():
        nonlocal page
        try:
            if page and not page.is_closed():
                return page
        except Exception:  # noqa: BLE001
            pass
        alive = [p for p in context.pages if not p.is_closed()]
        page = alive[-1] if alive else context.new_page()
        return page

    def _on_popup(new_page):
        nonlocal page
        try:
            new_page.wait_for_load_state("domcontentloaded", timeout=6000)
            page = new_page
        except Exception:  # noqa: BLE001
            pass

    context.on("page", _on_popup)

    last_saved_sig: tuple[bool, bool, int] = (False, False, 0)

    def _maybe_save_on_change() -> None:
        nonlocal last_saved_sig
        flags = _cookie_flags(context)
        sig = (bool(flags["hasPrSocial"]), bool(flags["hasInstagramSession"]), int(flags["cookieCount"]))
        if sig != last_saved_sig and (sig[0] or sig[1]):
            save_cookies(context, cookies_file)
            last_saved_sig = sig

    def _goto_target(target_name: str) -> None:
        cur = _active_page()
        flags = _cookie_flags(context)
        if target_name == "prsocial_login":
            url = pr_base + pr_login
        elif target_name == "prsocial":
            url = (pr_base + "/tasks") if flags["hasPrSocial"] else (pr_base + pr_login)
        elif target_name == "instagram_login":
            url = ig_base + "/accounts/login/"
        elif target_name == "instagram":
            url = (ig_base + "/") if flags["hasInstagramSession"] else (ig_base + "/accounts/login/")
        else:
            raise ValueError("unsupported target")
        cur.goto(url, wait_until="domcontentloaded")
        cur.wait_for_timeout(900)
        if target_name.startswith("instagram"):
            _dismiss_ig_cookies(cur)

    stopping = False

    def _handle_sig(_signum, _frame):
        nonlocal stopping
        stopping = True

    signal.signal(signal.SIGTERM, _handle_sig)
    signal.signal(signal.SIGINT, _handle_sig)

    try:
        try:
            _goto_target(args.target if args.target in ("prsocial", "instagram", "prsocial_login", "instagram_login") else "prsocial")
        except Exception as exc:  # noqa: BLE001
            _emit({"ok": False, "error": str(exc)})
            return 1

        _emit({"ready": True, **_snap_payload(_active_page(), context)})

        while not stopping:
            line = sys.stdin.readline()
            if not line:
                break
            line = line.strip()
            if not line:
                continue
            try:
                req = json.loads(line)
                cmd = str(req.get("cmd") or "").strip()
                cur = _active_page()
                if cmd == "goto":
                    _goto_target(str(req.get("target") or "prsocial"))
                    save_cookies(context, cookies_file)
                    _emit(_snap_payload(_active_page(), context))
                elif cmd == "click":
                    x = max(0.0, min(float(VIEWPORT_W - 1), float(req.get("x", 0))))
                    y = max(0.0, min(float(VIEWPORT_H - 1), float(req.get("y", 0))))
                    cur.mouse.move(x, y, steps=3)
                    cur.mouse.click(x, y, delay=45)
                    cur.wait_for_timeout(160)
                    _maybe_save_on_change()
                    _emit(_snap_payload(_active_page(), context))
                elif cmd == "type":
                    text = str(req.get("text") or "")[:500]
                    if text:
                        cur.keyboard.type(text, delay=8)
                        cur.wait_for_timeout(100)
                    _emit(_snap_payload(_active_page(), context))
                elif cmd == "key":
                    key = str(req.get("key") or "")
                    if key not in ALLOWED_KEYS:
                        _emit({"ok": False, "error": "unsupported key"})
                        continue
                    cur.keyboard.press(key)
                    cur.wait_for_timeout(150)
                    _maybe_save_on_change()
                    _emit(_snap_payload(_active_page(), context))
                elif cmd == "scroll":
                    dy = max(-1200, min(1200, int(req.get("dy", 300))))
                    cur.mouse.wheel(0, dy)
                    cur.wait_for_timeout(120)
                    _emit(_snap_payload(_active_page(), context))
                elif cmd == "fill_credentials":
                    user_val = str(req.get("username") or "")[:200]
                    pass_val = str(req.get("password") or "")[:200]
                    auto_login = bool(req.get("autoLogin"))
                    if user_val:
                        user_loc = cur.locator(
                            'input[type="email"]:visible, input[name*="mail" i]:visible, '
                            'input[name*="user" i]:visible, input[name*="login" i]:visible, '
                            'input[type="text"]:visible'
                        ).first
                        if user_loc.count() > 0:
                            user_loc.click()
                            user_loc.fill("")
                            cur.keyboard.type(user_val, delay=8)
                    if pass_val:
                        pass_loc = cur.locator('input[type="password"]:visible').first
                        if pass_loc.count() > 0:
                            pass_loc.click()
                            pass_loc.fill("")
                            cur.keyboard.type(pass_val, delay=8)
                    if auto_login:
                        btn = _robot_button(cur)
                        if btn is not None:
                            click_safe(btn)
                            cur.wait_for_timeout(900)
                        if not _robot_passed(cur):
                            solve_turnstile(cur, attempts=2)
                        if _robot_passed(cur) or not _robot_button(cur):
                            _submit(cur, ["Sign in", "تسجيل الدخول", "دخول", "Log in"])
                            cur.wait_for_timeout(1600)
                    else:
                        cur.wait_for_timeout(180)
                    _maybe_save_on_change()
                    _emit(_snap_payload(_active_page(), context))
                elif cmd == "solve_robot":
                    if not _robot_passed(cur):
                        btn = _robot_button(cur)
                        if btn is not None:
                            click_safe(btn)
                            cur.wait_for_timeout(900)
                        solve_turnstile(cur, attempts=2)
                    if bool(req.get("submit")) and _robot_passed(cur):
                        _submit(cur, ["Sign in", "تسجيل الدخول", "دخول", "Log in"])
                        cur.wait_for_timeout(1600)
                    _maybe_save_on_change()
                    _emit(_snap_payload(_active_page(), context))
                elif cmd == "screenshot":
                    _maybe_save_on_change()
                    _emit(_snap_payload(_active_page(), context))
                elif cmd in ("save_and_close", "close"):
                    saved = save_cookies(context, cookies_file)
                    flags = _cookie_flags(context)
                    _emit({"ok": True, "closed": True, "saved": saved, **flags})
                    break
                else:
                    _emit({"ok": False, "error": "unknown cmd"})
            except Exception as exc:  # noqa: BLE001
                _emit({"ok": False, "error": str(exc)[:300]})
    finally:
        try:
            save_cookies(context, cookies_file)
        except Exception:  # noqa: BLE001
            pass
        try:
            context.close()
        except Exception:  # noqa: BLE001
            pass
        try:
            pw.stop()
        except Exception:  # noqa: BLE001
            pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
