"""Collector settings. Values come from environment variables with safe defaults."""

from __future__ import annotations

import os
from pathlib import Path

# collector/app/config.py -> parents[2] is the repository root
PROJECT_ROOT = Path(__file__).resolve().parents[2]

DEFAULT_DB_PATH = PROJECT_ROOT / "db" / "data" / "docker_status.db"


def get_db_path() -> Path:
    """Return the SQLite file path (override with COLLECTOR_DB_PATH)."""
    override = os.environ.get("COLLECTOR_DB_PATH")
    return Path(override) if override else DEFAULT_DB_PATH
