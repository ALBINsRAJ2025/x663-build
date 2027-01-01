#!/usr/bin/env python3
"""Shared state helpers for the X663 build dashboard and action wrapper."""

import fcntl
import json
import os
import tempfile
import time
from contextlib import contextmanager
from datetime import datetime, timezone

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
STATE_PATH = os.environ.get("X663_DASHBOARD_STATE", os.path.join(BASE_DIR, "state.json"))
LOCK_PATH = os.environ.get("X663_DASHBOARD_LOCK", os.path.join(BASE_DIR, "state.lock"))
LOG_DIR = os.environ.get("X663_DASHBOARD_LOGS", os.path.join(BASE_DIR, "logs"))
MAX_ACTIONS = 100


def iso_now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def boot_id():
    try:
        with open("/proc/sys/kernel/random/boot_id", "r") as f:
            return f.read().strip()
    except OSError:
        return ""


def pid_alive(pid):
    if not pid:
        return False
    try:
        os.kill(int(pid), 0)
        return True
    except (OSError, ValueError):
        return False


@contextmanager
def state_lock():
    os.makedirs(os.path.dirname(LOCK_PATH), exist_ok=True)
    with open(LOCK_PATH, "a+") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


def default_state():
    return {"version": 1, "next_id": 1, "actions": []}


def load_state_unlocked():
    try:
        with open(STATE_PATH, "r") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            raise ValueError("state is not an object")
        data.setdefault("version", 1)
        data.setdefault("next_id", 1)
        data.setdefault("actions", [])
        return data
    except (OSError, ValueError, json.JSONDecodeError):
        return default_state()


def save_state_unlocked(state):
    os.makedirs(os.path.dirname(STATE_PATH), exist_ok=True)
    if len(state.get("actions", [])) > MAX_ACTIONS:
        state["actions"] = state["actions"][:MAX_ACTIONS]
    fd, tmp = tempfile.mkstemp(prefix=".state.", dir=os.path.dirname(STATE_PATH))
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(state, f, indent=2, sort_keys=False)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, STATE_PATH)
    finally:
        try:
            if os.path.exists(tmp):
                os.unlink(tmp)
        except OSError:
            pass


def repair_stale_actions_unlocked(state):
    """Mark running actions that cannot be alive anymore as interrupted."""
    changed = False
    current_boot = boot_id()
    now = iso_now()
    for action in state.get("actions", []):
        if action.get("status") != "running":
            continue
        same_boot = action.get("boot_id") == current_boot
        if not same_boot or not pid_alive(action.get("pid")):
            action["status"] = "interrupted"
            action["ended_at"] = action.get("ended_at") or now
            action["exit_code"] = action.get("exit_code")
            changed = True
    return changed


def load_state_repair():
    with state_lock():
        state = load_state_unlocked()
        if repair_stale_actions_unlocked(state):
            save_state_unlocked(state)
        return state


def update_state(fn):
    with state_lock():
        state = load_state_unlocked()
        repair_stale_actions_unlocked(state)
        result = fn(state)
        save_state_unlocked(state)
        return result
