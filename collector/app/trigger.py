"""
Manual refresh requests from the dashboard.

Protocol (shared with frontend/app/trigger.py):
- the dashboard creates `<trigger dir>/refresh.request` when a user clicks Refresh;
- the collector sees the file, runs a pass, then deletes the file;
- while the file exists, the dashboard shows the request as pending.

A plain file keeps the services decoupled: the dashboard never talks to
Docker and keeps read-only access to the database.
"""

from __future__ import annotations

from pathlib import Path

REQUEST_FILENAME = "refresh.request"


def is_requested(trigger_dir: Path) -> bool:
    """True if the dashboard asked for a collection pass."""
    return (trigger_dir / REQUEST_FILENAME).exists()


def clear(trigger_dir: Path) -> None:
    """Mark the request as done (the dashboard then reloads the page)."""
    (trigger_dir / REQUEST_FILENAME).unlink(missing_ok=True)
