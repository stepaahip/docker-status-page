"""Dashboard settings. Values come from environment variables with safe defaults."""

from __future__ import annotations

import os
from pathlib import Path

# frontend/app/config.py -> parents[2] is the repository root
PROJECT_ROOT = Path(__file__).resolve().parents[2]

DEFAULT_DB_PATH = PROJECT_ROOT / "db" / "data" / "docker_status.db"
DEFAULT_TRIGGER_DIR = PROJECT_ROOT / "db" / "trigger"
# Collector default interval is 30 s; three missed passes = stale data
DEFAULT_STALE_AFTER_SECONDS = 90
DEFAULT_REFRESH_SECONDS = 30


def get_db_path() -> Path:
    """SQLite file written by the collector (DASHBOARD_DB_PATH)."""
    override = os.environ.get("DASHBOARD_DB_PATH")
    return Path(override) if override else DEFAULT_DB_PATH


def get_trigger_dir() -> Path:
    """
    Directory shared with the collector for manual refresh and log requests
    (DASHBOARD_TRIGGER_DIR).
    """
    override = os.environ.get("DASHBOARD_TRIGGER_DIR")
    return Path(override) if override else DEFAULT_TRIGGER_DIR


def _get_positive_int(name: str, default: int) -> int:
    """Read a positive integer from the environment or fail with a clear message."""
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


def get_build_info() -> dict[str, str]:
    """
    Version of this build, set in the Docker image at build time (APP_VERSION,
    GIT_COMMIT, BUILD_DATE). The version comes from the git tag: "1.0.0" for a
    release, e.g. "1.0.0-3-gabc1234" between releases, "dev" when not set.
    """
    return {
        "version": os.environ.get("APP_VERSION", "").strip() or "dev",
        "revision": os.environ.get("GIT_COMMIT", "").strip(),
        "build_date": os.environ.get("BUILD_DATE", "").strip(),
    }
