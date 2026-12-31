"""
Collector settings. Values come from environment variables with safe defaults.

The getters read `os.environ` by default. The ones that can also be changed on
the dashboard's Settings page accept another mapping (`env`): app/settings.py
passes the environment with the saved web values on top, so a value from the
page is checked by exactly the same rules as the environment variable.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Mapping, Optional

# collector/app/config.py -> parents[2] is the repository root
PROJECT_ROOT = Path(__file__).resolve().parents[2]

DEFAULT_DB_PATH = PROJECT_ROOT / "db" / "data" / "docker_status.db"
DEFAULT_TRIGGER_DIR = PROJECT_ROOT / "db" / "trigger"
DEFAULT_INTERVAL_SECONDS = 30
DEFAULT_MAX_WORKERS = 8
DEFAULT_LOG_LEVEL = "INFO"
DEFAULT_LOGS_MAX_MB = 50
DEFAULT_DISK_USAGE_INTERVAL_SECONDS = 300
DEFAULT_EVENTS_RETENTION_DAYS = 7
DEFAULT_HISTORY_MINUTES = 60
MAX_HISTORY_MINUTES = 24 * 60
LOG_LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR")

# Dashboard settings that can be changed on the Settings page. The dashboard
# applies them itself; the collector only checks a web value before saving it
# (same rules as frontend/app/config.py).
DEFAULT_DASHBOARD_REFRESH_SECONDS = 30
DEFAULT_DASHBOARD_STALE_AFTER_SECONDS = 90
DASHBOARD_THEMES = ("light", "dark", "system")
DEFAULT_DASHBOARD_THEME = "light"

Env = Optional[Mapping[str, str]]


def get_db_path() -> Path:
    """Return the SQLite file path (override with COLLECTOR_DB_PATH)."""
    override = os.environ.get("COLLECTOR_DB_PATH")
    return Path(override) if override else DEFAULT_DB_PATH


def _get_int(name: str, default: int, env: Env = None) -> int:
    """Read an integer from the environment or fail with a clear message."""
    raw = (os.environ if env is None else env).get(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return int(raw)
    except ValueError:
        raise ValueError(f"{name} must be an integer, got {raw!r}") from None


def _get_positive_int(name: str, default: int, env: Env = None) -> int:
    """The same, but the value must be 1 or more."""
    value = _get_int(name, default, env)
    if value <= 0:
        raise ValueError(f"{name} must be greater than 0, got {value}")
    return value


def get_interval_seconds(env: Env = None) -> int:
    """Pause between collection passes (COLLECTOR_INTERVAL_SECONDS)."""
    return _get_positive_int("COLLECTOR_INTERVAL_SECONDS", DEFAULT_INTERVAL_SECONDS, env)


def get_max_workers() -> int:
    """How many containers are inspected in parallel (COLLECTOR_MAX_WORKERS)."""
    return _get_positive_int("COLLECTOR_MAX_WORKERS", DEFAULT_MAX_WORKERS)


def _get_choice(
    name: str, choices: tuple[str, ...], default: str, env: Env = None, upper: bool = False
) -> str:
    """Read one of the allowed values (case-insensitive) or fail with a clear message."""
    raw = (os.environ if env is None else env).get(name, "").strip()
    if raw == "":
        return default
    value = raw.upper() if upper else raw.lower()
    if value not in choices:
        raise ValueError(f"{name} must be one of {', '.join(choices)}, got {raw!r}")
    return value


def get_log_level(env: Env = None) -> str:
    """Logging level: DEBUG, INFO, WARNING or ERROR (COLLECTOR_LOG_LEVEL, default INFO)."""
    return _get_choice("COLLECTOR_LOG_LEVEL", LOG_LEVELS, DEFAULT_LOG_LEVEL, env, upper=True)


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


def _get_bool(name: str, default: bool, env: Env = None) -> bool:
    """Read true/false (also 1/0, yes/no, on/off) or fail with a clear message."""
    raw = (os.environ if env is None else env).get(name, "").strip().lower()
    if raw == "":
        return default
    if raw in {"1", "true", "yes", "on"}:
        return True
    if raw in {"0", "false", "no", "off"}:
        return False
    raise ValueError(f"{name} must be true or false, got {raw!r}")


def get_collect_size(env: Env = None) -> bool:
    """
    Collect container disk usage (COLLECTOR_COLLECT_SIZE, default true).
    Set to false on hosts where size calculation is slow.
    """
    return _get_bool("COLLECTOR_COLLECT_SIZE", True, env)


def get_inspect_show_secrets() -> bool:
    """
    Allow the dashboard's "Show values" button on the inspect page
    (COLLECTOR_INSPECT_SHOW_SECRETS, default false). Without it, secret-looking
    environment variable values are always hidden in inspect data.
    """
    return _get_bool("COLLECTOR_INSPECT_SHOW_SECRETS", False)


def get_logs_max_mb(env: Env = None) -> int:
    """
    Size cap for container logs requested from the dashboard
    (COLLECTOR_LOGS_MAX_MB, default 50). Bigger logs keep only the newest part.
    """
    return _get_positive_int("COLLECTOR_LOGS_MAX_MB", DEFAULT_LOGS_MAX_MB, env)


def get_logs_max_bytes(env: Env = None) -> int:
    """The same cap in bytes."""
    return get_logs_max_mb(env) * 1024 * 1024


def get_disk_usage_interval_seconds(env: Env = None) -> int:
    """
    How often volume sizes and real image disk usage are measured with
    `docker system df` (COLLECTOR_DISK_USAGE_INTERVAL_SECONDS, default 300).
    Docker scans volume contents for this, so it runs less often than a pass.
    Turned off together with the other sizes by COLLECTOR_COLLECT_SIZE=false.
    """
    return _get_positive_int(
        "COLLECTOR_DISK_USAGE_INTERVAL_SECONDS", DEFAULT_DISK_USAGE_INTERVAL_SECONDS, env
    )


def get_events_retention_days(env: Env = None) -> int:
    """
    How long Docker events are kept (COLLECTOR_EVENTS_RETENTION_DAYS, default 7).
    Independent of it, at most events.MAX_EVENTS rows are kept.
    """
    return _get_positive_int("COLLECTOR_EVENTS_RETENTION_DAYS", DEFAULT_EVENTS_RETENTION_DAYS, env)


def get_history_minutes(env: Env = None) -> int:
    """
    How long the metrics history for the charts on the container page is kept
    (COLLECTOR_HISTORY_MINUTES, default 60, at most 24 hours); 0 turns it off.
    Independent of it, at most db.MAX_HISTORY_ROWS rows are kept.
    """
    name = "COLLECTOR_HISTORY_MINUTES"
    value = _get_int(name, DEFAULT_HISTORY_MINUTES, env)
    if not 0 <= value <= MAX_HISTORY_MINUTES:
        raise ValueError(f"{name} must be between 0 (off) and {MAX_HISTORY_MINUTES}, got {value}")
    return value


def check_dashboard_setting(name: str, value: str) -> None:
    """
    Check a dashboard setting changed on the Settings page before it is saved;
    raises ValueError with the same message the dashboard would give at start.
    """
    env = {name: value}
    if name == "DASHBOARD_REFRESH_SECONDS":
        _get_positive_int(name, DEFAULT_DASHBOARD_REFRESH_SECONDS, env)
    elif name == "DASHBOARD_STALE_AFTER_SECONDS":
        _get_positive_int(name, DEFAULT_DASHBOARD_STALE_AFTER_SECONDS, env)
    elif name == "DASHBOARD_THEME":
        _get_choice(name, DASHBOARD_THEMES, DEFAULT_DASHBOARD_THEME, env)
    else:
        raise ValueError(f"{name} is not a dashboard setting")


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
