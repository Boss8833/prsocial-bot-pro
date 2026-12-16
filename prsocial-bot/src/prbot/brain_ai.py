"""Optional Gemini AI fallback brain for unfamiliar screens or layout changes.

Only invoked when the fast, deterministic DOM brain cannot resolve what to do
and GEMINI_API_KEY is configured in the server environment. Strictly server-side.
"""
from __future__ import annotations

import json
import os
import re
import time
from typing import Any

import requests

from .util import get_logger

log = get_logger("brain_ai")

MODEL_NAME = "gemini-4-hydrogen"
INTERACTIONS_URL = "https://generativelanguage.googleapis.com/v1beta/interactions"

_LAST_CALL_AT = 0.0
_HOUR_CALLS: list[float] = []


def available() -> bool:
    key = (os.environ.get("GEMINI_API_KEY") or "").strip()
    return bool(key and key != "MY_GEMINI_API_KEY")


def _scrub(text: str) -> str:
    clean = re.sub(r"(sessionid|token|password|cookie)\s*[:=]\s*\S+", "[redacted]", text or "", flags=re.I)
    return clean[:1200]


def _extract_json(text: str) -> dict[str, Any]:
    raw = (text or "").strip()
    if not raw:
        return {}
    if raw.startswith("```"):
        raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw, flags=re.S).strip()
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else {}
    except Exception:  # noqa: BLE001
        m = re.search(r"\{[\s\S]*\}", raw)
        if m:
            try:
                parsed = json.loads(m.group(0))
                return parsed if isinstance(parsed, dict) else {}
            except Exception:  # noqa: BLE001
                return {}
        return {}


def decide_recovery(
    state: dict[str, Any],
    target: str,
    goal: str = "verify_task",
    endpoint_url: str = INTERACTIONS_URL,
    sequence: list[str] | None = None,
) -> dict[str, Any]:
    """Ask Gemini what single recovery action to take on an unexpected screen.

    Returns {} when GEMINI_API_KEY is unset, rate-limited locally, or the API fails.
    """
    global _LAST_CALL_AT, _HOUR_CALLS
    api_key = (os.environ.get("GEMINI_API_KEY") or "").strip()
    if not api_key or api_key == "MY_GEMINI_API_KEY":
        return {}

    now = time.time()
    if now - _LAST_CALL_AT < 15:
        return {}
    _HOUR_CALLS = [t for t in _HOUR_CALLS if now - t < 3600]
    if len(_HOUR_CALLS) >= 30:
        log.debug("brain_ai: hourly safety cap reached (30 calls/hr)")
        return {}

    _LAST_CALL_AT = now
    _HOUR_CALLS.append(now)

    modal = state.get("modal") or {}
    candidates = []
    for key in ("continue_buttons", "verify_buttons", "next_buttons"):
        for item in (state.get(key) or [])[:4]:
            candidates.append({"kind": key, "hit": item.get("hit", ""), "text": _scrub(item.get("text", "")), "context": _scrub(item.get("context", ""))})
    for item in (modal.get("buttons") or [])[:6]:
        if not item.get("disabled"):
            candidates.append({"kind": "modal_" + str(item.get("kind") or "btn"), "hit": item.get("hit", ""), "text": _scrub(item.get("text", ""))})
    for item in (state.get("target_hits") or [])[:3]:
        candidates.append({"kind": "target_hit", "hit": item.get("hit", ""), "text": _scrub(item.get("text", ""))})
    for item in (state.get("active_hits") or [])[:3]:
        candidates.append({"kind": "active_hit", "hit": item.get("hit", ""), "text": _scrub(item.get("text", ""))})

    compact = {
        "goal": goal,
        "target": (target or "").lstrip("@"),
        "path": state.get("path") or "",
        "sequence_so_far": list(sequence or [])[-8:],
        "modal": {
            "open": bool(modal.get("open")),
            "verdict": modal.get("verdict") or "",
            "handle": modal.get("handle") or "",
            "text": _scrub(modal.get("text") or ""),
        },
        "alerts": state.get("alerts") or [],
        "candidates": candidates,
        "visible_actions": [_scrub(a) for a in (state.get("visible_actions") or [])[:12]],
    }

    prompt = (
        "You control an automated task browser following a strict sequence:\n"
        "1) Open task on /tasks -> click 'بدء' -> read IG link\n"
        "2) Execute Follow/Like on Instagram tab\n"
        "3) Return to PR.SOCIAL (/tasks banner 'مواصلة' or active modal or /my-tasks -> 'قيد التنفيذ') -> click 'التحقق من متابعتي'\n"
        "4) Wait briefly -> if 'قيد المراجعة' / 'تم الإرسال للمراجعة', click 'المهمة التالية' (do NOT wait 60m)\n"
        "Pick the single safest next action from the observed state JSON and sequence_so_far.\n"
        "Rules:\n"
        "- Only return action='click' with an exact 'hit' ID present in candidates.\n"
        "- If page refreshed and shows 'مواصلة' / 'قيد التنفيذ', click it.\n"
        "- If modal shows 'التحقق من متابعتي' for target, click it.\n"
        "- If no match exists on current screen, pick 'open_tasks', 'open_my_tasks', 'reload', or 'skip'.\n"
        "State:\n" + json.dumps(compact, ensure_ascii=False)
    )

    body = {
        "model": MODEL_NAME,
        "input": prompt,
        "store": False,
        "generation_config": {"thinking_level": "low"},
        "response_format": {
            "type": "text",
            "mime_type": "application/json",
            "schema": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": ["click", "open_tasks", "open_my_tasks", "reload", "back", "wait", "skip"],
                    },
                    "hit": {"type": "string"},
                    "reason": {"type": "string"},
                },
                "required": ["action", "hit", "reason"],
            },
        },
    }

    try:
        resp = requests.post(
            endpoint_url,
            headers={
                "Content-Type": "application/json",
                "x-goog-api-key": api_key,
                "User-Agent": "aistudio-build",
            },
            json=body,
            timeout=12,
        )
        if resp.status_code != 200:
            log.debug("brain_ai HTTP %s: %s", resp.status_code, resp.text[:200])
            return {}
        data = resp.json() or {}
        out_text = data.get("output_text") or ""
        if not out_text and isinstance(data.get("outputs"), list):
            for out in reversed(data["outputs"]):
                if isinstance(out, dict) and out.get("text"):
                    out_text = out["text"]
                    break
        if not out_text and isinstance(data.get("steps"), list):
            for st in reversed(data["steps"]):
                if isinstance(st, dict) and st.get("text"):
                    out_text = st["text"]
                    break
        decision = _extract_json(out_text)
        act = str(decision.get("action") or "").strip()
        if act not in ("click", "open_tasks", "open_my_tasks", "reload", "back", "wait", "skip"):
            return {}
        valid_hits = {c.get("hit") for c in candidates if c.get("hit")}
        hit = str(decision.get("hit") or "").strip()
        if act == "click" and hit not in valid_hits:
            return {}
        log.info("brain_ai decided: action=%s hit=%s reason=%s", act, hit, decision.get("reason", ""))
        return {"action": act, "hit": hit, "reason": str(decision.get("reason") or "")[:160]}
    except Exception as exc:  # noqa: BLE001
        log.debug("brain_ai request failed: %s", exc)
        return {}


def decide_ig_recovery(
    ig_state: dict[str, Any],
    username: str,
    endpoint_url: str = INTERACTIONS_URL,
) -> dict[str, Any]:
    """Ask Gemini how to handle an unfamiliar Instagram screen or popup."""
    global _LAST_CALL_AT, _HOUR_CALLS
    api_key = (os.environ.get("GEMINI_API_KEY") or "").strip()
    if not api_key or api_key == "MY_GEMINI_API_KEY":
        return {}

    now = time.time()
    if now - _LAST_CALL_AT < 15:
        return {}
    _HOUR_CALLS = [t for t in _HOUR_CALLS if now - t < 3600]
    if len(_HOUR_CALLS) >= 30:
        return {}

    _LAST_CALL_AT = now
    _HOUR_CALLS.append(now)

    candidates = []
    for key in ("dismiss_buttons", "follow_buttons", "following_buttons"):
        for item in (ig_state.get(key) or [])[:5]:
            candidates.append({"kind": key, "hit": item.get("hit", ""), "text": _scrub(item.get("text", ""))})
    if not candidates:
        return {}

    compact = {
        "username": (username or "").lstrip("@"),
        "screen": ig_state.get("screen") or "unknown",
        "snippet": _scrub(ig_state.get("snippet") or ""),
        "candidates": candidates,
    }
    body = {
        "model": MODEL_NAME,
        "input": (
            "You control an automated Instagram profile tab trying to dismiss consent/popups or click Follow.\n"
            "Never click Following/Unfollow/Message.\n"
            "Choose 'click' with an exact hit from candidates, or 'reload'/'skip'.\n"
            + json.dumps(compact, ensure_ascii=False)
        ),
        "store": False,
        "generation_config": {"thinking_level": "low"},
        "response_format": {
            "type": "text",
            "mime_type": "application/json",
            "schema": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["click", "reload", "skip"]},
                    "hit": {"type": "string"},
                    "reason": {"type": "string"},
                },
                "required": ["action", "hit", "reason"],
            },
        },
    }
    try:
        resp = requests.post(
            endpoint_url,
            headers={"Content-Type": "application/json", "x-goog-api-key": api_key, "User-Agent": "aistudio-build"},
            json=body,
            timeout=10,
        )
        if resp.status_code != 200:
            return {}
        data = resp.json() or {}
        out_text = data.get("output_text") or ""
        decision = _extract_json(out_text)
        act = str(decision.get("action") or "").strip()
        if act not in ("click", "reload", "skip"):
            return {}
        valid_hits = {c.get("hit") for c in candidates if c.get("hit")}
        hit = str(decision.get("hit") or "").strip()
        if act == "click" and hit not in valid_hits:
            return {}
        log.info("brain_ai IG decided: action=%s hit=%s reason=%s", act, hit, decision.get("reason", ""))
        return {"action": act, "hit": hit, "reason": str(decision.get("reason") or "")[:160]}
    except Exception:  # noqa: BLE001
        return {}

