"""Notifications: console summary + optional Telegram messages."""
from __future__ import annotations

import json
import urllib.request
from typing import Any

from .util import get_logger

log = get_logger("notify")


class Notifier:
    def __init__(self, token: str = "", chat_id: str = ""):
        self.token = token or ""
        self.chat_id = chat_id or ""

    @property
    def enabled(self) -> bool:
        return bool(self.token and self.chat_id)

    def send(self, text: str, urgent: bool = False) -> bool:
        text = (text or "").strip()
        if not text:
            return False
        if not self.enabled:
            log.info("NOTIFY: %s", text)
            return False
        url = "https://api.telegram.org/bot%s/sendMessage" % self.token
        payload = json.dumps({"chat_id": self.chat_id, "text": text}).encode("utf-8")
        req = urllib.request.Request(
            url, data=payload, headers={"Content-Type": "application/json"}
        )
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                return resp.status == 200
        except Exception as exc:  # noqa: BLE001
            log.warning("telegram send failed: %s", exc)
            return False

    def summary(self, stats: dict[str, Any], extra: str = "") -> None:
        msg = (
            "PR.SOCIAL run finished | done=%s failed=%s earned=$%s"
            % (stats.get("completed"), stats.get("failed"), stats.get("earned"))
        )
        pending = float(stats.get("pending") or 0.0)
        if pending:
            msg += " (under review: $%s)" % pending
        if extra:
            msg += " | " + extra
        self.send(msg)
