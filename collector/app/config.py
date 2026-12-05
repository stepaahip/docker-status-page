"""Collector settings. Values come from environment variables with safe defaults."""

from __future__ import annotations

import os
from pathlib import Path

# collector/app/config.py -> parents[2] is the repository root
PROJECT_ROOT = Path(__file__).resolve().parents[2]

DEFAULT_DB_PATH = PROJECT_ROOT / "db" / "data" / "docker_status.db"
DEFAULT_TRIGGER_DIR = PROJECT_ROOT / "db" / "trigger"
DEFAULT_INTERVAL_SECONDS = 30
DEFAULT_MAX_WORKERS = 8
DEFAULT_LOG_LEVEL = "INFO"
DEFAULT_LOGS_MAX_MB = 50
DEFAULT_DISK_USAGE_INTERVAL_SECONDS = 300


def get_db_path() -> Path:
    """Return the SQLite file path (override with COLLECTOR_DB_PATH)."""
    override = os.environ.get("COLLECTOR_DB_PATH")
    return Path(override) if override else DEFAULT_DB_PATH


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


def get_interval_seconds() -> int:
    """Pause between collection passes (COLLECTOR_INTERVAL_SECONDS)."""
    return _get_positive_int("COLLECTOR_INTERVAL_SECONDS", DEFAULT_INTERVAL_SECONDS)


def get_max_workers() -> int:
    """How many containers are inspected in parallel (COLLECTOR_MAX_WORKERS)."""
    return _get_positive_int("COLLECTOR_MAX_WORKERS", DEFAULT_MAX_WORKERS)


def get_log_level() -> str:
    """Logging level name, e.g. DEBUG or INFO (COLLECTOR_LOG_LEVEL)."""
    return os.environ.get("COLLECTOR_LOG_LEVEL", DEFAULT_LOG_LEVEL).upper()


def get_trigger_dir() -> Path:
    """Directory shared with the dashboard for manual refresh requests (COLLECTOR_TRIGGER_DIR)."""
    override = os.environ.get("COLLECTOR_TRIGGER_DIR")
    return Path(override) if override else DEFAULT_TRIGGER_DIR


def get_heartbeat_file() -> Path | None:
    """
    File touched after every successful pass, used by the container health
    check (COLLECTOR_HEARTBEAT_FILE). Disabled when not set.
    """
    override = os.environ.get("COLLECTOR_HEARTBEAT_FILE")
    return Path(override) if override else None


def _get_bool(name: str, default: bool) -> bool:
    """Read true/false (also 1/0, yes/no, on/off) or fail with a clear message."""
    raw = os.environ.get(name, "").strip().lower()
    if raw == "":
        return default
    if raw in {"1", "true", "yes", "on"}:
        return True
    if raw in {"0", "false", "no", "off"}:
        return False
    raise ValueError(f"{name} must be true or false, got {raw!r}")


def get_collect_size() -> bool:
    """
    Collect container disk usage (COLLECTOR_COLLECT_SIZE, default true).
    Set to false on hosts where size calculation is slow.
    """
    return _get_bool("COLLECTOR_COLLECT_SIZE", True)


def get_inspect_show_secrets() -> bool:
    """
    Allow the dashboard's "Show values" button on the inspect page
    (COLLECTOR_INSPECT_SHOW_SECRETS, default false). Without it, secret-looking
    environment variable values are always hidden in inspect data.
    """
    return _get_bool("COLLECTOR_INSPECT_SHOW_SECRETS", False)


def get_logs_max_bytes() -> int:
    """
    Size cap for container logs requested from the dashboard
    (COLLECTOR_LOGS_MAX_MB, default 50). Bigger logs keep only the newest part.
    """
    return _get_positive_int("COLLECTOR_LOGS_MAX_MB", DEFAULT_LOGS_MAX_MB) * 1024 * 1024


def get_disk_usage_interval_seconds() -> int:
    """
    How often volume sizes and real image disk usage are measured with
    `docker system df` (COLLECTOR_DISK_USAGE_INTERVAL_SECONDS, default 300).
    Docker scans volume contents for this, so it runs less often than a pass.
    Turned off together with the other sizes by COLLECTOR_COLLECT_SIZE=false.
    """
    return _get_positive_int("COLLECTOR_DISK_USAGE_INTERVAL_SECONDS", DEFAULT_DISK_USAGE_INTERVAL_SECONDS)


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
