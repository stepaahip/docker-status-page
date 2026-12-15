"""
Docker events: periods, action names and a readable description of each event.
Pure functions, easy to unit test. The events themselves are stored by the
collector (collector/app/events.py).
"""

from __future__ import annotations

import time
from typing import Any, Dict, Optional

from app.state import NORMAL_EXIT_CODES, exit_code_meaning

# Same list as the collector stores, in the order of a container's life
ACTIONS = {
    "create": "created",
    "start": "started",
    "health_status": "health",
    "kill": "killed",
    "die": "exited",
    "oom": "out of memory",
    "restart": "restarted",
    "destroy": "removed",
}

# Period filter of the Events page: key -> seconds (None = everything stored)
PERIODS = {"1h": 3600, "24h": 86400, "7d": 7 * 86400, "all": None}
PERIOD_TITLES = {"1h": "Last hour", "24h": "24 hours", "7d": "7 days", "all": "All"}
DEFAULT_PERIOD = "24h"
# Rows on the Events page and in "Recent events" on the container page
EVENTS_PAGE_LIMIT = 500
RECENT_EVENTS_LIMIT = 10

SIGNALS = {
    1: "SIGHUP",
    2: "SIGINT",
    3: "SIGQUIT",
    6: "SIGABRT",
    9: "SIGKILL",
    10: "SIGUSR1",
    12: "SIGUSR2",
    15: "SIGTERM",
    19: "SIGSTOP",
}


def since_nano(period: str, now: Optional[float] = None) -> int:
    """Start of a period as Docker timeNano (0 = everything)."""
    seconds = PERIODS.get(period)
    if seconds is None:
        return 0
    now = time.time() if now is None else now
    return int((now - seconds) * 1_000_000_000)


def signal_name(value: Optional[str]) -> str:
    """'15' -> 'SIGTERM'; names and unknown numbers are shown as they are."""
    if not value:
        return "unknown signal"
    if value.isdigit():
        return SIGNALS.get(int(value), f"signal {value}")
    return value


def describe_event(event: Dict[str, Any]) -> Dict[str, str]:
    """
    Label, details and tone (good / bad / warn / neutral, used for the badge
    colour) of one stored event.
    """
    action = event.get("action") or ""
    label = ACTIONS.get(action, action)
    detail = ""
    tone = "neutral"
    if action == "start":
        tone = "good"
    elif action == "die":
        code = event.get("exit_code")
        if code is not None:
            detail = f"exit code {code} ({exit_code_meaning(code)})"
            tone = "neutral" if code in NORMAL_EXIT_CODES else "bad"
    elif action == "oom":
        tone = "bad"
    elif action == "kill":
        name = signal_name(event.get("signal"))
        detail = name
        # SIGTERM is what `docker stop` sends first; SIGKILL means it had to be forced
        tone = "neutral" if name == "SIGTERM" else "warn"
    elif action == "restart":
        tone = "warn"
    elif action == "health_status":
        health = event.get("health") or "unknown"
        label = health
        tone = {"healthy": "good", "unhealthy": "bad"}.get(health, "warn")
    return {"label": label, "detail": detail, "tone": tone}
