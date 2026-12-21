"""Configuration loading: JSON file + environment overrides + sane defaults."""
from __future__ import annotations

import copy
import json
import os
from typing import Any

DEFAULTS: dict[str, Any] = {
    "state_dir": "./state",
    "browser": {
        "headless": True,
        "executable_path": "",
        "proxy": "",
        "user_agent": "",
        "locale": "ar",
        "timezone": "Africa/Cairo",
        "slow_mo_ms": 0,
        "viewport": {"width": 1280, "height": 900},
        "cookies_file": "./state/cookies.json",
        # spare cookie files (a second instagram account): the bot uses
        # them one after the other when the session of the first one dies
        "cookies_files": [],
        # missing_only: keep the cookies the browser profile already has
        # always: overwrite them with the ones of the cookie file
        "seed_mode": "missing_only",
    },
    "prsocial": {
        "base_url": "https://pr.social",
        "username": "",
        "password": "",
        "totp_secret": "",
        "login_path": "/login",
        "tasks_path": "/tasks",
        "language": "ar",
    },
    "instagram": {
        "base_url": "https://www.instagram.com",
        "username": "",
        "password": "",
        "totp_secret": "",
        "max_follows_per_hour": 60,
    },
    "runner": {
        "networks": ["instagram"],
        "max_tasks": 0,
        "max_duration_min": 0,
        "min_reward": 0.0,
        "delay_min_sec": 4,
        "delay_max_sec": 12,
        "verify_timeout_sec": 240,
        "verify_poll_sec": 3,
        "action_timeout_sec": 45,
        "max_consecutive_errors": 3,
        "dry_run": False,
        "like_after_follow": False,
        "wait_when_restricted": True,
        "restricted_poll_sec": 120,
        "stop_when_no_tasks": False,
        "idle_poll_sec": 60,
        "idle_max_sec": 180,
        # grace window for the platform to pay a task it just reviewed
        "review_grace_sec": 2,
        # how long the bot waits before it tries the instagram session again
        "ig_retry_sec": 30,
        # where the bot writes what it is doing right now (inside the
        # state dir of the run)
        "status_file": "status.json",
        # how long a second instance waits for the lock of the state dir
        "lock_wait_sec": 0,
        # how many refused tasks ("كل الأماكن محجوزة") the bot walks through
        # with the "next task" button before it gives up
        "max_task_refusals": 8,
        # never confirm a task on the platform if instagram is unreachable:
        # require an actual confirmed follow/like before pressing Verify.
        "confirm_without_instagram": False,
        # how many tries a stuck task gets before it is cancelled, so it
        # does not block every new task of the account
        "max_stuck_tries": 3,
        # the platform refused every campaign of the list: wait this long
        # before trying again
        "platform_refusal_wait_sec": 120,
        # 0 means no limit at all: the bot never stops because of a number
        # of open tasks.  The platform decides what is possible - if it
        # refuses a task the bot moves to the next one and tries again.
        "max_open_tasks": 0,
        # batch task discovery settings: scan multiple cards at once into an
        # in-memory queue and execute them sequentially without reloading /tasks
        "batch_size": 20,
        "batch_scrolls": 4,
        "fetch_retries": 2,
    },
    "notify": {"telegram_token": "", "telegram_chat_id": ""},
}

_ENV_MAP = {
    "PRBOT_PR_USERNAME": ("prsocial", "username"),
    "PRBOT_PR_PASSWORD": ("prsocial", "password"),
    "PRBOT_IG_USERNAME": ("instagram", "username"),
    "PRBOT_IG_PASSWORD": ("instagram", "password"),
    "PRBOT_IG_TOTP": ("instagram", "totp_secret"),
    "PRBOT_PR_TOTP": ("prsocial", "totp_secret"),
    "PRBOT_PROXY": ("browser", "proxy"),
    "PRBOT_HEADLESS": ("browser", "headless"),
    "PRBOT_TELEGRAM_TOKEN": ("notify", "telegram_token"),
    "PRBOT_TELEGRAM_CHAT": ("notify", "telegram_chat_id"),
}


def _deep_merge(base: dict, over: dict) -> dict:
    out = copy.deepcopy(base)
    for key, value in (over or {}).items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = value
    return out


class Config:
    def __init__(self, data: dict[str, Any]):
        self.data = data

    def __getitem__(self, key: str) -> Any:
        return self.data[key]

    def get(self, path: str, default: Any = None) -> Any:
        node: Any = self.data
        for part in path.split("."):
            if not isinstance(node, dict) or part not in node:
                return default
            node = node[part]
        return node

    @property
    def state_dir(self) -> str:
        path = os.path.abspath(self.get("state_dir", "./state"))
        os.makedirs(path, exist_ok=True)
        return path

    def session_dir(self, name: str) -> str:
        path = os.path.join(self.state_dir, name)
        os.makedirs(path, exist_ok=True)
        return path

    def validate(self) -> list[str]:
        problems: list[str] = []
        if not self.get("prsocial.username"):
            problems.append("prsocial.username is empty (pr.social login)")
        if not self.get("prsocial.password"):
            problems.append("prsocial.password is empty (pr.social login)")
        if not self.get("instagram.username"):
            problems.append("instagram.username is empty (Instagram login)")
        if not self.get("instagram.password"):
            problems.append("instagram.password is empty (Instagram login)")
        return problems

    def summary(self) -> str:
        def mask(v: str) -> str:
            return (v[:2] + "***") if v else "(unset)"

        return (
            "pr.social=%s user=%s | instagram=%s user=%s | headless=%s proxy=%s"
            % (
                self.get("prsocial.base_url"),
                mask(self.get("prsocial.username", "")),
                self.get("instagram.base_url"),
                mask(self.get("instagram.username", "")),
                self.get("browser.headless"),
                "yes" if self.get("browser.proxy") else "no",
            )
        )


def load_config(path: str | None) -> Config:
    data = copy.deepcopy(DEFAULTS)
    base_dir = os.getcwd()
    if path:
        path = os.path.abspath(path)
        if not os.path.exists(path):
            raise FileNotFoundError("config file not found: %s" % path)
        with open(path, "r", encoding="utf-8") as fh:
            data = _deep_merge(data, json.load(fh))
        base_dir = os.path.dirname(path)
    for env_key, (section, field) in _ENV_MAP.items():
        raw = os.environ.get(env_key)
        if raw is None:
            continue
        if isinstance(data[section].get(field), bool):
            data[section][field] = raw.strip().lower() in ("1", "true", "yes", "on")
        else:
            data[section][field] = raw
    # Relative paths belong to the config file, not to the current working
    # directory: running the bot from another folder must still find
    # state/ and the cookie jar.
    state_dir = str(data.get("state_dir") or "")
    if state_dir and not os.path.isabs(state_dir):
        data["state_dir"] = os.path.normpath(os.path.join(base_dir, state_dir))
    cookies_file = str((data.get("browser") or {}).get("cookies_file") or "")
    if cookies_file and not os.path.isabs(cookies_file):
        data["browser"]["cookies_file"] = os.path.normpath(os.path.join(base_dir, cookies_file))
    data["_base_dir"] = base_dir
    return Config(data)
