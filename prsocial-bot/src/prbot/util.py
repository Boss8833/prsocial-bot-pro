"""Shared helpers: logging, TOTP (RFC 6238), timing, text utilities."""
from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import os
import random
import re
import struct
import sys
import time
from datetime import datetime, timezone

LOG_FORMAT = "%(asctime)s | %(levelname)-7s | %(name)-11s | %(message)s"


def setup_logging(level: str = "INFO", logfile: str | None = None) -> None:
    """Configure root logger once: console + optional rotating-ish file."""
    root = logging.getLogger()
    if getattr(root, "_prbot_ready", False):
        root.setLevel(getattr(logging, str(level).upper(), logging.INFO))
        return
    root.setLevel(getattr(logging, str(level).upper(), logging.INFO))
    fmt = logging.Formatter(LOG_FORMAT, datefmt="%H:%M:%S")
    sh = logging.StreamHandler(sys.stdout)
    sh.setFormatter(fmt)
    root.addHandler(sh)
    if logfile:
        os.makedirs(os.path.dirname(os.path.abspath(logfile)), exist_ok=True)
        fh = logging.FileHandler(logfile, encoding="utf-8")
        fh.setFormatter(logging.Formatter(LOG_FORMAT))
        root.addHandler(fh)
    root._prbot_ready = True


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(name)


def utcnow_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def sleep_jitter(low: float, high: float) -> float:
    """Sleep a random amount of seconds between low and high."""
    low = max(0.0, float(low))
    high = max(low, float(high))
    delay = random.uniform(low, high)
    time.sleep(delay)
    return delay


def totp_now(secret: str, digits: int = 6, period: int = 30, offset: int = 0) -> str:
    """RFC 6238 TOTP from a base32 secret (no external dependency)."""
    key = (secret or "").strip().replace(" ", "").upper()
    key += "=" * (-len(key) % 8)
    try:
        hmac_key = base64.b32decode(key, casefold=True)
    except Exception as exc:  # noqa: BLE001
        raise ValueError("invalid base32 TOTP secret: %s" % exc) from exc
    counter = int(time.time()) // period + offset
    msg = struct.pack(">Q", counter)
    digest = hmac.new(hmac_key, msg, hashlib.sha1).digest()
    off = digest[-1] & 0x0F
    code = (struct.unpack(">I", digest[off:off + 4])[0] & 0x7FFFFFFF) % (10 ** digits)
    return str(code).zfill(digits)


def read_code_file(path: str, timeout_sec: float = 0.0, poll: float = 3.0) -> str:
    """Read a one-time code from a file (used for manual 2FA fallback).

    If timeout_sec > 0 the file is polled until it contains a non-empty code.
    """
    deadline = time.time() + timeout_sec
    while True:
        try:
            with open(path, "r", encoding="utf-8") as fh:
                value = fh.read().strip()
            if value:
                return value.splitlines()[0].strip()
        except FileNotFoundError:
            pass
        except OSError:
            pass
        if time.time() >= deadline:
            raise TimeoutError("no code appeared in %s" % path)
        time.sleep(poll)


def normalize_space(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip())


def contains_any(text: str, needles: list[str]) -> bool:
    low = (text or "").lower()
    return any((n or "").lower() in low for n in needles if n)


def price_of(text: str) -> float:
    """Extract the first dollar amount in a text fragment."""
    m = re.search(r"(\$?\s*\d+[.,]?\d*)", (text or "").replace(" ", ""))
    if not m:
        return 0.0
    raw = m.group(1).replace("$", "").strip().replace(",", ".")
    try:
        return float(raw)
    except ValueError:
        return 0.0


def handle_of(text: str) -> str:
    """Extract an @handle from a text fragment."""
    m = re.search(r"@([A-Za-z0-9._]+)", text or "")
    return m.group(1) if m else ""
