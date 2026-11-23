"""
Manual refresh requests to the collector.

Protocol (shared with collector/app/trigger.py):
- the dashboard creates `<trigger dir>/refresh.request` when a user clicks Refresh;
- the collector sees the file, runs a pass, then deletes the file;
- while the file exists, the request is pending.

If the collector is down, the file is never deleted. A request older than
PENDING_TIMEOUT_SECONDS is therefore treated as abandoned, so the button
does not stay disabled forever and a new request can be made.
"""

from __future__ import annotations

import time
from pathlib import Path

REQUEST_FILENAME = "refresh.request"
PENDING_TIMEOUT_SECONDS = 120


def _request_path(trigger_dir: Path) -> Path:
    return trigger_dir / REQUEST_FILENAME


def is_pending(trigger_dir: Path) -> bool:
    """True if a recent request is waiting for the collector."""
    path = _request_path(trigger_dir)
    try:
        age = time.time() - path.stat().st_mtime
    except FileNotFoundError:
        return False
    return age < PENDING_TIMEOUT_SECONDS


def request_refresh(trigger_dir: Path) -> bool:
    """
    Ask the collector for a pass. Returns False if a request is already
    pending (repeated clicks do not queue extra passes).
    """
    if is_pending(trigger_dir):
        return False
    trigger_dir.mkdir(parents=True, exist_ok=True)
    # Overwrites an abandoned request; the content is informational only
    _request_path(trigger_dir).write_text(f"{time.time():.0f}\n")
    return True
