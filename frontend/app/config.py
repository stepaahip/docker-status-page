"""
Dashboard settings. Values come from environment variables with safe defaults.

The getters read `os.environ` by default. The ones that can also be changed on
the Settings page accept another mapping (`env`): app/settings.py passes the
environment with the saved web values on top, so a web value is checked by
exactly the same rules (the collector checks them with the same rules too,
see collector/app/config.py).
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Mapping, Optional

Env = Optional[Mapping[str, str]]

# frontend/app/config.py -> parents[2] is the repository root
PROJECT_ROOT = Path(__file__).resolve().parents[2]

DEFAULT_DB_PATH = PROJECT_ROOT / "db" / "data" / "docker_status.db"
DEFAULT_TRIGGER_DIR = PROJECT_ROOT / "db" / "trigger"
# Collector default interval is 30 s; three missed passes = stale data
DEFAULT_STALE_AFTER_SECONDS = 90
DEFAULT_REFRESH_SECONDS = 30
# Host names the dashboard answers to (the HTTP Host header without the port).
# Requests for any other host get 400: this stops DNS rebinding, where a
# malicious website points its own domain at 127.0.0.1 and then reads the
# dashboard from the user's browser as if it were the same site.
DEFAULT_ALLOWED_HOSTS = ("127.0.0.1", "localhost", "[::1]")
# Colour theme: "system" follows the browser / OS setting (prefers-color-scheme)
THEMES = ("light", "dark", "system")
DEFAULT_THEME = "light"
# Source code, documentation and releases (footer and About page)
PROJECT_URL = "https://github.com/stepaahip/docker-status-page"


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


def _get_positive_int(name: str, default: int, env: Env = None) -> int:
    """Read a positive integer from the environment or fail with a clear message."""
    raw = (os.environ if env is None else env).get(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        value = int(raw)
    except ValueError:
        raise ValueError(f"{name} must be an integer, got {raw!r}") from None
    if value <= 0:
        raise ValueError(f"{name} must be greater than 0, got {value}")
    return value


def get_stale_after_seconds(env: Env = None) -> int:
    """Data older than this is marked stale (DASHBOARD_STALE_AFTER_SECONDS)."""
    return _get_positive_int("DASHBOARD_STALE_AFTER_SECONDS", DEFAULT_STALE_AFTER_SECONDS, env)


def get_refresh_seconds(env: Env = None) -> int:
    """Browser auto-refresh period (DASHBOARD_REFRESH_SECONDS)."""
    return _get_positive_int("DASHBOARD_REFRESH_SECONDS", DEFAULT_REFRESH_SECONDS, env)


def get_theme(env: Env = None) -> str:
    """Colour theme: light, dark or system (DASHBOARD_THEME, default light)."""
    raw = (os.environ if env is None else env).get("DASHBOARD_THEME", "").strip().lower()
    if raw == "":
        return DEFAULT_THEME
    if raw not in THEMES:
        raise ValueError(f"DASHBOARD_THEME must be one of {', '.join(THEMES)}, got {raw!r}")
    return raw


def get_allowed_hosts() -> list[str]:
    """
    Host names the dashboard accepts (DASHBOARD_ALLOWED_HOSTS, comma-separated),
    e.g. "status.example.com" behind a reverse proxy, or the host's LAN address.
    "*.example.com" matches subdomains; "*" turns the check off (not recommended).
    """
    raw = os.environ.get("DASHBOARD_ALLOWED_HOSTS", "")
    hosts = [part.strip().lower() for part in raw.split(",") if part.strip()]
    if not hosts:
        return list(DEFAULT_ALLOWED_HOSTS)
    for host in hosts:
        # Same rule as Starlette's TrustedHostMiddleware, reported as a clear error
        if host != "*" and ("*" in host[1:] or (host.startswith("*") and not host.startswith("*."))):
            raise ValueError(
                f"DASHBOARD_ALLOWED_HOSTS: wildcards must look like '*.example.com', got {host!r}"
            )
        if ":" in host and not host.startswith("["):
            raise ValueError(f"DASHBOARD_ALLOWED_HOSTS: give host names without a port, got {host!r}")
    return hosts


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
