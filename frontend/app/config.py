"""Dashboard settings. Values come from environment variables with safe defaults."""

from __future__ import annotations

import os
from pathlib import Path

# frontend/app/config.py -> parents[2] is the repository root
PROJECT_ROOT = Path(__file__).resolve().parents[2]

DEFAULT_DB_PATH = PROJECT_ROOT / "db" / "data" / "docker_status.db"
# Collector default interval is 30 s; three missed passes = stale data
DEFAULT_STALE_AFTER_SECONDS = 90
DEFAULT_REFRESH_SECONDS = 30


def get_db_path() -> Path:
    """SQLite file written by the collector (DASHBOARD_DB_PATH)."""
    override = os.environ.get("DASHBOARD_DB_PATH")
    return Path(override) if override else DEFAULT_DB_PATH


def _get_positive_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        value = int(raw)
    except ValueError:
        raise ValueError(f"{name} must be an integer, got {raw!r}") from None
    if value <= 0:
        raise ValueError(f"{name} must be greater than 0, got {value}")
    return value


def get_stale_after_seconds() -> int:
    """Data older than this is marked stale (DASHBOARD_STALE_AFTER_SECONDS)."""
    return _get_positive_int("DASHBOARD_STALE_AFTER_SECONDS", DEFAULT_STALE_AFTER_SECONDS)


def get_refresh_seconds() -> int:
    """Browser auto-refresh period (DASHBOARD_REFRESH_SECONDS)."""
    return _get_positive_int("DASHBOARD_REFRESH_SECONDS", DEFAULT_REFRESH_SECONDS)
