"""Browser layer: persistent Chromium profile, proxy support, light anti-detection."""
from __future__ import annotations

import json
import os
import shutil
from typing import Any, Optional

from .config import Config
from .util import get_logger

log = get_logger("browser")

DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

HEADLESS_SHELL_CANDIDATES = [
    "/ms-playwright/chromium_headless_shell-*/chrome-headless-shell-linux64/chrome-headless-shell",
    "/ms-playwright/chromium_headless_shell-*/chrome-linux/headless_shell",
    os.path.expanduser("~/.cache/ms-playwright/chromium_headless_shell-*/chrome-headless-shell-linux64/chrome-headless-shell"),
]

CHROMIUM_CANDIDATES = [
    "/usr/local/bin/chromium",
    "/usr/local/bin/chromium-browser",
    "/usr/local/bin/google-chrome",
    "/usr/bin/chromium",
    "/usr/bin/google-chrome",
    "/ms-playwright/chromium-*/chrome-linux/chrome",
    "/ms-playwright/chromium-*/chrome-linux64/chrome",
    os.path.expanduser("~/.cache/ms-playwright/chromium-*/chrome-linux/chrome"),
]


def _pick_first_existing(candidates: list[str]) -> Optional[str]:
    import glob

    for cand in candidates:
        if "*" in cand:
            hits = sorted(glob.glob(cand))
            if hits:
                return hits[-1]
        elif os.path.exists(cand):
            return cand
    return None


def find_chromium(headless: bool = True) -> Optional[str]:
    """Locate a Chromium/Chrome binary usable by Playwright."""
    configured = os.environ.get("PRBOT_CHROMIUM", "")
    if configured and os.path.exists(configured):
        return configured
    if headless:
        shell = _pick_first_existing(HEADLESS_SHELL_CANDIDATES)
        if shell:
            return shell
    found_full = _pick_first_existing(CHROMIUM_CANDIDATES)
    if found_full:
        return found_full
    shell = _pick_first_existing(HEADLESS_SHELL_CANDIDATES)
    if shell:
        return shell
    return shutil.which("chromium") or shutil.which("chromium-browser") or shutil.which("google-chrome")


def proxy_options(proxy: str) -> Optional[dict[str, str]]:
    """Convert http://user:pass@host:port to a Playwright proxy dict."""
    if not proxy:
        return None
    from urllib.parse import urlparse

    parsed = urlparse(proxy if "://" in proxy else "http://" + proxy)
    server = "%s://%s" % (parsed.scheme or "http", parsed.hostname or "")
    if parsed.port:
        server += ":%d" % parsed.port
    out: dict[str, str] = {"server": server}
    if parsed.username:
        out["username"] = parsed.username
    if parsed.password:
        out["password"] = parsed.password
    return out


def _clear_stale_lock(profile_dir: str) -> None:
    """Remove the Chromium lock of a process that is not alive any more.

    A killed browser leaves its lock behind and the next start refuses to
    work ("Failed to create a ProcessSingleton").  The lock points to the
    pid of the old browser, so it can be cleared when that pid is gone.
    """
    lock = os.path.join(profile_dir, "SingletonLock")
    try:
        target = os.readlink(lock)
    except OSError:
        return
    pid = target.rsplit("-", 1)[-1]
    try:
        os.kill(int(pid), 0)
        return  # the browser is still running
    except (ValueError, ProcessLookupError):
        pass
    except PermissionError:
        return
    try:
        os.remove(lock)
        log.info("removed a stale browser lock (%s)", target)
    except OSError:
        pass


def launch(ctx: Config, profile_dir: str, headless: Optional[bool] = None):
    """Launch a persistent browser context so logins survive restarts."""
    os.environ.setdefault("NODE_OPTIONS", "--max-old-space-size=64")
    from playwright.sync_api import sync_playwright

    bcfg = ctx.get("browser", {})
    headless = bcfg.get("headless", True) if headless is None else headless
    low_mem = bool(bcfg.get("low_memory", True))
    executable = bcfg.get("executable_path") or find_chromium(headless=bool(headless))
    viewport = bcfg.get("viewport") or ({"width": 960, "height": 720} if low_mem else {"width": 1280, "height": 900})
    if low_mem and isinstance(viewport, dict) and viewport.get("width", 0) > 1024:
        viewport = {"width": 960, "height": 720}
    args = [
        "--no-sandbox",
        "--disable-dev-shm-usage",
        "--disable-gpu",
        "--disable-software-rasterizer",
        "--disable-extensions",
        "--disable-background-networking",
        "--disable-sync",
        "--disable-default-apps",
        "--mute-audio",
        "--disable-remote-fonts",
        "--autoplay-policy=document-user-activation-required",
        "--disable-site-isolation-trials",
        "--disable-features=IsolateOrigins,site-per-process,Translate,BackForwardCache,MediaRouter,OptimizationHints,AudioServiceOutOfProcess",
        "--renderer-process-limit=1",
        "--js-flags=--max-old-space-size=%d" % (64 if low_mem else 144),
        "--disk-cache-size=1",
        "--media-cache-size=1",
        "--aggressive-cache-discard",
        "--disable-blink-features=AutomationControlled",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-background-timer-throttling",
        "--disable-backgrounding-occluded-windows",
        "--disable-renderer-backgrounding",
        "--password-store=basic",
    ]
    if low_mem and headless:
        args.append("--no-zygote")
        if bool(bcfg.get("single_tab", False)):
            args.append("--single-process")
    log.info("launching chromium (headless=%s low_mem=%s) profile=%s", headless, low_mem, profile_dir)
    _clear_stale_lock(profile_dir)
    playwright = sync_playwright().start()
    context = playwright.chromium.launch_persistent_context(
        user_data_dir=profile_dir,
        headless=headless,
        executable_path=executable,
        args=args,
        viewport=viewport,
        user_agent=bcfg.get("user_agent") or DEFAULT_UA,
        locale=bcfg.get("locale") or "ar",
        timezone_id=bcfg.get("timezone") or "Africa/Cairo",
        proxy=proxy_options(bcfg.get("proxy", "")),
        ignore_https_errors=True,
        slow_mo=int(bcfg.get("slow_mo_ms") or 0),
    )
    context.set_default_timeout(int(bcfg.get("timeout_ms") or 30000))
    _harden(context)
    if low_mem:
        def _low_mem_route(route):
            req = route.request
            rtype = req.resource_type
            url = (req.url or "").lower()
            if rtype in ("media", "font", "texttrack", "manifest"):
                return route.abort()
            if any(t in url for t in (
                "googletagmanager.com", "google-analytics.com", "doubleclick.net",
                "connect.facebook.net/signals", "facebook.com/tr/",
                "logging_client_events", "instagram.com/logging/", "sentry.io",
                "graph.instagram.com/logging", "/ajax/bz", "/falco",
                "reels_tray", "feed/reels_media", "/qp/batch_fetch",
                "/fxcal/", "/direct_v2/", "/api/v1/stories/",
            )):
                return route.abort()
            if rtype == "image":
                # Keep images only on login / Cloudflare Turnstile pages
                if any(h in url for h in ("instagram.com", "cdninstagram.com", "fbcdn.net")):
                    return route.abort()
                if "pr.social" in url and "/login" not in url and "challenge" not in url:
                    return route.abort()
            return route.continue_()

        try:
            context.route("**/*", _low_mem_route)
        except Exception as exc:  # noqa: BLE001
            log.debug("low-memory media route failed: %s", exc)
    seed_cookies(context, bcfg.get("cookies_file") or "", mode=str(bcfg.get("seed_mode") or "missing_only"))
    return playwright, context


def seed_cookies(context, cookies_file: str, mode: str = "missing_only") -> int:
    """Import saved session cookies so a cloud bot can reuse a logged-in session.

    The persistent profile is the live session: importing a file cookie over
    a cookie the profile already holds can kill a working session, because
    sites rotate their session cookie.  With "missing_only" only the cookies
    the profile does not have yet are imported; "always" overwrites them and
    is used when the file really carries a newer session.
    """
    if not cookies_file:
        return 0
    path = os.path.abspath(cookies_file)
    if not os.path.exists(path):
        log.info("no cookie file at %s, logging in from scratch", path)
        return 0
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except Exception as exc:  # noqa: BLE001
        log.warning("could not read %s: %s", path, exc)
        return 0
    cookies = data.get("cookies") if isinstance(data, dict) else data
    if not isinstance(cookies, list):
        return 0

    existing = {}
    try:
        for c in context.cookies():
            existing[(c.get("name"), c.get("domain"), c.get("path") or "/")] = c.get("value")
    except Exception as exc:  # noqa: BLE001
        log.debug("could not read the profile cookies: %s", exc)

    clean = []
    skipped = 0
    for c in cookies:
        if not isinstance(c, dict) or not c.get("name"):
            continue
        item = {
            "name": c["name"],
            "value": c.get("value", ""),
            "domain": c.get("domain", ""),
            "path": c.get("path", "/"),
        }
        for key in ("url", "httpOnly", "secure", "sameSite", "expires"):
            if key in c and c[key] is not None:
                item[key] = c[key]
        key = (item["name"], item["domain"], item["path"])
        if mode != "always" and existing.get(key):
            skipped += 1
            continue
        clean.append(item)
    try:
        if clean:
            context.add_cookies(clean)
    except Exception as exc:  # noqa: BLE001
        log.warning("could not add cookies: %s", exc)
        return 0
    if skipped:
        log.info("kept %d cookie(s) the profile already had", skipped)
    log.info("imported %d cookies from %s", len(clean), path)
    return len(clean)


def save_cookies(context, cookies_file: str) -> int:
    """Write the live cookies of the browser back to the cookie file.

    Instagram rotates the session cookie while the bot works.  The cookie
    that is on the disk is therefore dead after a while, and the next start
    would import a session the platform already threw away.  Saving the
    cookies after every cycle keeps the file in sync with the live session.
    """
    if not cookies_file:
        return 0
    path = os.path.abspath(cookies_file)
    try:
        cookies = context.cookies()
    except Exception as exc:  # noqa: BLE001
        log.debug("could not read the cookies: %s", exc)
        return 0
    if not cookies:
        return 0
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(cookies, fh, indent=2)
        os.replace(tmp, path)
        os.chmod(path, 0o600)
    except Exception as exc:  # noqa: BLE001
        log.warning("could not save the cookies to %s: %s", path, exc)
        return 0
    names = sorted({c.get("name") for c in cookies})
    log.info("saved %d cookies to %s (%s)", len(cookies), path, ", ".join(names[:8]))
    try:
        save_sessionid(cookies, sessionid_path(path))
    except Exception as exc:  # noqa: BLE001
        log.debug("could not save the session id: %s", exc)
    return len(cookies)


def sessionid_path(cookies_file: str) -> str:
    """The sidecar file that keeps the live instagram session id."""
    base = os.path.abspath(cookies_file or ".")
    if os.path.isdir(base):
        base = os.path.join(base, "cookies.json")
    return os.path.join(os.path.dirname(base), "instagram.sessionid")


def sessionid_of(cookies) -> str:
    """The value of the sessionid cookie inside a list of cookies."""
    for c in cookies or []:
        if isinstance(c, dict) and c.get("name") == "sessionid" and c.get("value"):
            return str(c["value"])
    return ""


def save_sessionid(cookies, path: str) -> str:
    """Keep the newest instagram session id in its own file.

    Instagram rotates the session cookie while the bot works and the
    rotated value only lives inside the browser.  A browser that is closed
    cleanly drops the session cookie, so the value is written next to the
    cookie file: the next start restores the session from there instead of
    asking the user for a new one.
    """
    value = sessionid_of(cookies)
    if not value or not path:
        return ""
    item = None
    for c in cookies:
        if isinstance(c, dict) and c.get("name") == "sessionid":
            item = {
                "name": "sessionid",
                "value": c.get("value", ""),
                "domain": c.get("domain") or ".instagram.com",
                "path": c.get("path") or "/",
                "httpOnly": bool(c.get("httpOnly", True)),
                "secure": bool(c.get("secure", True)),
                "sameSite": c.get("sameSite") or "Lax",
            }
            break
    if item is None:
        return ""
    try:
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump([item], fh, indent=2)
        os.replace(tmp, path)
        os.chmod(path, 0o600)
    except Exception as exc:  # noqa: BLE001
        log.debug("could not write the session id file: %s", exc)
        return ""
    log.info("saved the instagram session id to %s", path)
    return str(item["value"])


def _harden(context) -> None:
    """Reduce the most obvious automation fingerprints."""
    try:
        context.add_init_script(
            "Object.defineProperty(navigator, 'webdriver', {get: () => undefined});"
        )
        context.add_init_script(
            "window.chrome = window.chrome || {runtime: {}};"
            "Object.defineProperty(navigator, 'languages', {get: () => ['ar-EG','ar','en-US','en']});"
            "Object.defineProperty(navigator, 'plugins', {get: () => [1,2,3,4,5]});"
        )
    except Exception as exc:  # noqa: BLE001
        log.debug("init scripts failed: %s", exc)
    try:
        context.grant_permissions(["clipboard-read", "clipboard-write"], origin="https://pr.social")
    except Exception:  # noqa: BLE001
        pass


def snapshot(context, name: str, state_dir: str) -> Optional[str]:
    """Save a screenshot of every open page (debugging aid)."""
    out_dir = os.path.join(state_dir, "debug")
    os.makedirs(out_dir, exist_ok=True)
    paths = []
    for idx, page in enumerate(context.pages):
        try:
            path = os.path.join(out_dir, "%s-%d.png" % (name, idx))
            page.screenshot(path=path, full_page=False)
            paths.append(path)
        except Exception:  # noqa: BLE001
            continue
    return paths[0] if paths else None
