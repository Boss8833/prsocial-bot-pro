"""Cloudflare Turnstile solver (screenshot driven, human-like click).

Ported from the user-supplied approach: find the orange Cloudflare logo inside
the rendered widget, click the checkbox ~270px to its left, then verify the
green check (or the cf-turnstile-response token).
"""
from __future__ import annotations

import io
import time

from .util import get_logger

log = get_logger("turnstile")

try:
    from PIL import Image
    import numpy as np
except Exception:  # noqa: BLE001
    Image = None
    np = None

try:
    from scipy import ndimage
except Exception:  # noqa: BLE001
    ndimage = None


def _array(png: bytes):
    if Image is None or np is None:
        return None
    im = Image.open(io.BytesIO(png)).convert("RGB")
    return np.array(im)


def _orange_clusters(png: bytes):
    """Bounding boxes of the orange Cloudflare logo inside the screenshot."""
    a = _array(png)
    if a is None:
        return []
    orange = (
        (a[:, :, 0] > 170)
        & (a[:, :, 1] > 60)
        & (a[:, :, 1] < 170)
        & (a[:, :, 2] < 90)
    )
    if ndimage is not None:
        try:
            labeled, _ = ndimage.label(orange)
            boxes = ndimage.find_objects(labeled)
            out = []
            for b in boxes:
                if b[1] is None or b[0] is None:
                    continue
                out.append((b[1].start, b[0].start, b[1].stop, b[0].stop))
            if out:
                return out
        except Exception:  # noqa: BLE001
            pass
    ys, xs = np.nonzero(orange)
    if len(xs) == 0:
        return []
    clusters = []
    for x, y in zip(xs.tolist(), ys.tolist()):
        placed = False
        for c in clusters:
            if abs(c[0] - x) < 40 and abs(c[1] - y) < 40:
                c[0] = (c[0] + x) // 2
                c[1] = (c[1] + y) // 2
                c[2] = min(c[2], x)
                c[3] = min(c[3], y)
                c[4] = max(c[4], x)
                c[5] = max(c[5], y)
                placed = True
                break
        if not placed:
            clusters.append([x, y, x, y, x, y])
    return [(c[2], c[3], c[4], c[5]) for c in clusters]


def _green_check(png: bytes) -> bool:
    """True when the widget shows the green success check."""
    a = _array(png)
    if a is None:
        return False
    arr = a.astype(int)
    r, g, b = arr[:, :, 0], arr[:, :, 1], arr[:, :, 2]
    mask = (g > 110) & (r < 110) & (b < 150) & ((g - r) > 45) & ((g - b) > 25)
    return int(mask.sum()) > 40


def human_click(page, x: int, y: int, steps: int = 12) -> None:
    """Click with a small human-like movement."""
    try:
        page.mouse.move(max(0, x - 30), max(0, y + 15), steps=4)
        page.wait_for_timeout(90)
        page.mouse.move(x, y, steps=steps)
        page.wait_for_timeout(130)
        page.mouse.down()
        page.wait_for_timeout(95)
        page.mouse.up()
    except Exception as exc:  # noqa: BLE001
        log.debug("human click failed: %s", exc)


def _token(page) -> str:
    try:
        return page.eval_on_selector('input[name="cf-turnstile-response"]', "el => el.value") or ""
    except Exception:  # noqa: BLE001
        return ""


def _widget_box(page):
    # Bounding box of the Turnstile widget.
    # The widget lives inside a CLOSED shadow root, so CSS selectors cannot
    # reach it. The frame object can still hand us its element handle.
    for frame in page.frames:
        url = frame.url or ""
        if "challenges.cloudflare.com" not in url:
            continue
        try:
            element = frame.frame_element()
            box = element.bounding_box()
            if box and box.get("width", 0) > 60 and box.get("height", 0) > 20:
                return box
        except Exception:  # noqa: BLE001
            continue
    # fallback for a non shadow DOM widget
    for sel in ("iframe[src*=challenges]", "iframe[src*=turnstile]", ".cf-turnstile"):
        try:
            loc = page.locator(sel).first
            if loc.count():
                box = loc.bounding_box()
                if box and box.get("width", 0) > 60:
                    return box
        except Exception:  # noqa: BLE001
            continue
    return None


def _checkbox_points(box):
    # The checkbox sits on the right edge of the widget on RTL pages
    # (PR.SOCIAL is Arabic) and on the left edge on LTR pages.
    mid_y = box["y"] + box["height"] / 2.0
    return [
        (box["x"] + box["width"] - 26, mid_y),
        (box["x"] + 26, mid_y),
    ]


def solve_turnstile(page, attempts: int = 5) -> bool:
    # Solve the visible Turnstile widget by clicking its checkbox.
    for attempt in range(attempts):
        time.sleep(2.0)
        box = _widget_box(page)
        if not box:
            log.info("turnstile: widget frame not found")
            try:
                if not page.query_selector('input[name="cf-turnstile-response"]'):
                    return True
            except Exception:  # noqa: BLE001
                return True
            continue

        clip = {
            "x": max(0, box["x"] - 4),
            "y": max(0, box["y"] - 4),
            "width": box["width"] + 8,
            "height": box["height"] + 8,
        }
        points = _checkbox_points(box)
        for (px, py) in points:
            log.info("turnstile: clicking the checkbox at (%d, %d)", int(px), int(py))
            human_click(page, int(px), int(py))
            for _ in range(8):
                time.sleep(1.5)
                if _token(page):
                    log.info("turnstile: token received")
                    return True
                try:
                    if _green_check(page.screenshot(clip=clip)):
                        log.info("turnstile: solved")
                        return True
                except Exception:  # noqa: BLE001
                    pass
            # the first candidate failed, try the mirrored one
        log.info("turnstile: attempt %d finished, widget still pending", attempt + 1)
    return False
