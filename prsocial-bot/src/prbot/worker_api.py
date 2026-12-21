"""Hardened PR.SOCIAL Public API v1 client for 24/7 bot continuity.

Zero browser scraping of pr.social is needed: every service lookup, account link,
confirmation check, pace check, order pull, settlement report, ignore, and cancel
goes through https://api.pr.social/api/v1.

Security:
  - API token is read from an argument or PR_SOCIAL_API_KEY env var.
  - Token values are scrubbed from all logs and exception messages.
"""

from __future__ import annotations

import logging
import os
import re
import time
from typing import Any, Optional

import requests

API_BASE_DEFAULT = "https://api.pr.social/api/v1"
PROGRAM_HEADER_RE = re.compile(r"^[A-Za-z0-9-]{3,32}/[^\s]{1,32}$")
TRANSIENT_ERRORS = {"server_error", "service_unavailable", "busy"}

log = logging.getLogger("prbot.worker_api")


def redact_token(text: str, token: str) -> str:
    if not token or not text:
        return text
    return text.replace(token, "prsa_***")


def normalize_identity(raw: str, platform: str = "instagram") -> str:
    """Normalize name, @name, or profile URL to PR.SOCIAL's canonical identity."""
    candidate = (raw or "").strip()
    if not candidate:
        return ""
    if candidate.startswith(("http://", "https://")):
        parts = [p for p in candidate.split("?")[0].split("#")[0].split("/") if p]
        candidate = parts[-1] if parts else ""
    candidate = candidate.lstrip("@").lower()
    if platform == "instagram":
        return candidate[:30]
    return candidate[:100]


class PRSocialWorkerAPI:
    """Thread-friendly HTTP client with automatic cooldowns and safe retries."""

    def __init__(
        self,
        api_token: Optional[str] = None,
        base_url: str = API_BASE_DEFAULT,
        program_header: Optional[str] = None,
        timeout_sec: int = 20,
        max_retries: int = 3,
    ) -> None:
        self.api_token = (api_token or os.environ.get("PR_SOCIAL_API_KEY", "")).strip()
        self.base_url = base_url.rstrip("/")
        self.timeout_sec = timeout_sec
        self.max_retries = max_retries

        prog = (program_header or os.environ.get("PR_SOCIAL_PROGRAM", "")).strip()
        self.program_header = prog if PROGRAM_HEADER_RE.match(prog) else ""

        self.session = requests.Session()
        self.session.headers.update({"Accept": "application/json"})
        if self.program_header:
            self.session.headers.update({"X-PR-Program": self.program_header})

        # Cooldown tracking (unix timestamp when allowed again)
        self._global_cooldown_until: float = 0.0
        self._service_cooldowns: dict[int, float] = {}
        self._account_service_cooldowns: dict[tuple[int, str], float] = {}
        self._account_cooldowns: dict[str, float] = {}

    @property
    def configured(self) -> bool:
        return bool(self.api_token)

    # ---------------------------------------------------------------- cooldowns
    def service_wait_sec(self, service_id: int) -> float:
        now = time.time()
        return max(0.0, self._global_cooldown_until - now, self._service_cooldowns.get(service_id, 0.0) - now)

    def account_wait_sec(self, account: str, service_id: Optional[int] = None) -> float:
        now = time.time()
        acct = normalize_identity(account)
        waits = [
            self._global_cooldown_until - now,
            self._account_cooldowns.get(acct, 0.0) - now,
        ]
        if service_id is not None:
            waits.append(self._account_service_cooldowns.get((service_id, acct), 0.0) - now)
        return max(0.0, *waits)

    def mark_account_cooldown(self, account: str, seconds: float) -> None:
        acct = normalize_identity(account)
        if acct and seconds > 0:
            until = time.time() + seconds
            self._account_cooldowns[acct] = max(self._account_cooldowns.get(acct, 0.0), until)

    def mark_service_cooldown(self, service_id: int, seconds: float) -> None:
        if seconds > 0:
            until = time.time() + seconds
            self._service_cooldowns[service_id] = max(self._service_cooldowns.get(service_id, 0.0), until)

    def _record_error_cooldown(
        self,
        data: dict[str, Any],
        service_id: Optional[int] = None,
        account: Optional[str] = None,
        is_batch: bool = False,
    ) -> None:
        err = data.get("error")
        retry_after = float(data.get("retry_after") or 0)
        if not err:
            return
        if err == "empty":
            wait = retry_after if retry_after > 0 else 60.0
            if not is_batch and account and service_id is not None:
                acct = normalize_identity(account)
                self._account_service_cooldowns[(service_id, acct)] = time.time() + wait
            elif service_id is not None:
                self.mark_service_cooldown(service_id, wait)
        elif err == "flood":
            wait = retry_after if retry_after > 0 else 15.0
            if not is_batch and account:
                self.mark_account_cooldown(account, wait)
            elif service_id is not None:
                self.mark_service_cooldown(service_id, wait)
            else:
                self._global_cooldown_until = max(self._global_cooldown_until, time.time() + wait)
        elif err in {"account_limit", "account_paused"} and account:
            wait = retry_after if retry_after > 0 else 60.0
            self.mark_account_cooldown(account, wait)

    # ---------------------------------------------------------------- transport
    def _request(
        self,
        method: str,
        path: str,
        *,
        auth: bool = True,
        params: Optional[dict[str, Any]] = None,
        json_body: Optional[dict[str, Any]] = None,
        allow_retry: bool = True,
        service_id: Optional[int] = None,
        account: Optional[str] = None,
        is_batch: bool = False,
    ) -> dict[str, Any]:
        if auth and not self.api_token:
            return {"error": "api_token_not_configured"}

        url = f"{self.base_url}{path}"
        query: dict[str, Any] = {}
        if auth:
            query["api_token"] = self.api_token
        if params:
            for k, v in params.items():
                if v is not None and v != "":
                    query[k] = v

        attempts = self.max_retries if allow_retry else 1
        last_error: dict[str, Any] = {"error": "upstream_unreachable"}

        for attempt in range(1, attempts + 1):
            try:
                if method == "POST":
                    resp = self.session.post(url, params=query, json=json_body or {}, timeout=self.timeout_sec)
                else:
                    resp = self.session.get(url, params=query, timeout=self.timeout_sec)

                # IP-level flood (HTTP 429)
                if resp.status_code == 429:
                    retry_header = resp.headers.get("Retry-After") or "15"
                    try:
                        wait = max(1.0, float(retry_header))
                    except ValueError:
                        wait = 15.0
                    self._global_cooldown_until = max(self._global_cooldown_until, time.time() + wait)
                    log.warning("HTTP 429 on %s; waiting %.0fs", path, wait)
                    if attempt < attempts:
                        time.sleep(min(wait, 60.0))
                        continue
                    return {"error": "flood", "retry_after": int(wait)}

                # Temporary server error (HTTP 500+)
                if resp.status_code >= 500:
                    backoff = min(30.0, 2.0 ** attempt)
                    log.warning("HTTP %s on %s (attempt %d/%d); backing off %.0fs", resp.status_code, path, attempt, attempts, backoff)
                    last_error = {"error": "server_error", "http_status": resp.status_code}
                    if attempt < attempts:
                        time.sleep(backoff)
                        continue
                    return last_error

                try:
                    data = resp.json()
                except ValueError:
                    last_error = {"error": "bad_json", "http_status": resp.status_code}
                    if attempt < attempts:
                        time.sleep(min(10.0, 2.0 ** attempt))
                        continue
                    return last_error

                if not isinstance(data, dict):
                    return {"error": "invalid_response_shape"}

                err = data.get("error")
                if err in TRANSIENT_ERRORS and attempt < attempts:
                    backoff = min(30.0, 2.0 ** attempt)
                    log.warning("API transient error %s on %s (attempt %d/%d); backing off %.0fs", err, path, attempt, attempts, backoff)
                    time.sleep(backoff)
                    last_error = data
                    continue

                if err:
                    self._record_error_cooldown(data, service_id=service_id, account=account, is_batch=is_batch)
                return data

            except requests.RequestException as exc:
                safe_msg = redact_token(str(exc), self.api_token)
                backoff = min(30.0, 2.0 ** attempt)
                log.warning("Network error on %s (%s) attempt %d/%d", path, safe_msg, attempt, attempts)
                last_error = {"error": "network_error", "detail": safe_msg}
                if attempt < attempts:
                    time.sleep(backoff)
                    continue

        return last_error

    # ------------------------------------------------------------------ methods
    def health(self) -> dict[str, Any]:
        return self._request("GET", "/health", auth=False)

    def services(self) -> dict[str, Any]:
        return self._request("GET", "/services")

    def list_accounts(
        self,
        platform: Optional[str] = None,
        status: Optional[str] = "active",
        page: int = 1,
        limit: int = 100,
    ) -> dict[str, Any]:
        return self._request(
            "GET",
            "/accounts",
            params={"platform": platform, "status": status, "page": page, "limit": min(500, max(1, limit))},
        )

    def add_accounts(self, platform: str, usernames: list[str | dict[str, str]]) -> dict[str, Any]:
        if not usernames:
            return {"error": "usernames_required"}
        return self._request(
            "POST",
            "/accounts/add",
            json_body={"platform": platform.lower(), "usernames": usernames[:1000]},
        )

    def unlink_accounts(self, platform: str, usernames: list[str]) -> dict[str, Any]:
        if not usernames:
            return {"error": "usernames_required"}
        return self._request(
            "POST",
            "/accounts/unlink",
            json_body={"platform": platform.lower(), "usernames": usernames[:1000]},
        )

    def confirm_accounts(
        self,
        usernames: Optional[list[str]] = None,
        post: bool = False,
        fresh: bool = False,
    ) -> dict[str, Any]:
        joined = ",".join(usernames[:500]) if usernames else None
        return self._request(
            "GET",
            "/accounts/confirm",
            params={
                "usernames": joined,
                "post": "1" if post else None,
                "fresh": "1" if post and fresh else None,
            },
        )

    def account_limits(self, usernames: Optional[list[str]] = None, page: int = 1) -> dict[str, Any]:
        joined = ",".join(usernames[:500]) if usernames else None
        return self._request(
            "GET",
            "/accounts/limits",
            params={"usernames": joined, "page": None if joined else page},
        )

    def get_orders(self, service_id: int, count: int = 50) -> dict[str, Any]:
        safe_count = max(1, min(200, int(count)))
        return self._request(
            "POST",
            "/getOrders",
            json_body={"service_id": int(service_id), "count": safe_count},
            service_id=int(service_id),
            is_batch=True,
        )

    def report_batch(self, reports: list[dict[str, Any]]) -> dict[str, Any]:
        if not reports:
            return {"error": "reports_required"}
        return self._request(
            "POST",
            "/report",
            json_body={"reports": reports[:500]},
            is_batch=True,
        )

    def get_order(self, service_id: int, account_identity: str) -> dict[str, Any]:
        acct = normalize_identity(account_identity)
        return self._request(
            "GET",
            "/getOrder",
            params={"service_id": int(service_id), "account_identity": acct},
            service_id=int(service_id),
            account=acct,
            is_batch=False,
        )

    def check(self, order_id: int, account_identity: str) -> dict[str, Any]:
        acct = normalize_identity(account_identity)
        return self._request(
            "GET",
            "/check",
            params={"order_id": int(order_id), "account_identity": acct},
            account=acct,
            is_batch=False,
        )

    def ignore(self, order_id: int, account_identity: str) -> dict[str, Any]:
        acct = normalize_identity(account_identity)
        return self._request(
            "GET",
            "/ignore",
            params={"order_id": int(order_id), "account_identity": acct},
            account=acct,
            is_batch=False,
        )

    def cancel(self, order_id: int, account_identity: str) -> dict[str, Any]:
        acct = normalize_identity(account_identity)
        return self._request(
            "GET",
            "/cancel",
            params={"order_id": int(order_id), "account_identity": acct},
            account=acct,
            is_batch=False,
        )
