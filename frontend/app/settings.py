"""
Settings page: environment variables as the base, values saved on the page as overrides.

The dashboard never writes the database. A change goes to the collector as a
request file (protocol in collector/app/settings.py), the collector checks it
with the start-up rules, saves it in `ui_settings` and applies it.

- Collector settings: the collector publishes their effective value, environment
  value and source in `app_status` ("settings"); this page only shows it.
- Dashboard settings (DASHBOARD_*): the collector cannot see the dashboard's
  environment, so the dashboard puts the saved values on top of its own
  environment itself, on every page view, with the same getters as at start.
  If the saved values no longer fit, all of them are ignored and the page says why.
"""

from __future__ import annotations

import json
import logging
import os
import re
import secrets
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Tuple

from app import config, db

logger = logging.getLogger(__name__)

SETTINGS_SUBDIR = "settings"
# Protects the shared volume from filling up with unanswered requests
MAX_PENDING_REQUESTS = 5
# Same value as in the collector: older requests are dropped there
REQUEST_TTL_SECONDS = 120
REQUEST_ID_RE = re.compile(r"^[0-9a-f]{32}$")
MAX_VALUE_LENGTH = 32


@dataclass(frozen=True)
class Field:
    """One setting on the page (the collector keeps the same list of keys)."""

    key: str
    label: str
    help: str
    service: str  # "dashboard" or "collector": which service applies it
    kind: str  # "int", "bool" or "choice"
    choices: Tuple[str, ...] = ()
    unit: str = ""
    minimum: int = 1  # for the input field; the collector checks the value


FIELDS = (
    Field(
        "DASHBOARD_THEME",
        "Theme",
        "Light, dark, or follow the browser / operating system setting.",
        "dashboard",
        "choice",
        ("light", "dark", "system"),
    ),
    Field(
        "DASHBOARD_REFRESH_SECONDS",
        "Auto-refresh",
        "How often the pages reload themselves.",
        "dashboard",
        "int",
        unit="s",
    ),
    Field(
        "DASHBOARD_STALE_AFTER_SECONDS",
        "Stale data warning",
        'Show "data is stale" when the last collector pass is older than this.',
        "dashboard",
        "int",
        unit="s",
    ),
    Field(
        "COLLECTOR_INTERVAL_SECONDS",
        "Collection interval",
        "Pause between collection passes.",
        "collector",
        "int",
        unit="s",
    ),
    Field(
        "COLLECTOR_COLLECT_SIZE",
        "Measure disk usage",
        "Container sizes and volume sizes (docker system df). Turn off where it is slow.",
        "collector",
        "bool",
        ("true", "false"),
    ),
    Field(
        "COLLECTOR_DISK_USAGE_INTERVAL_SECONDS",
        "Disk usage interval",
        "How often volume sizes and real image disk usage are measured.",
        "collector",
        "int",
        unit="s",
    ),
    Field(
        "COLLECTOR_LOGS_MAX_MB",
        "Log size cap",
        "Bigger container logs keep only the newest part. Above 70 MB also raise "
        "COLLECTOR_MEMORY_LIMIT in .env.",
        "collector",
        "int",
        unit="MB",
    ),
    Field(
        "COLLECTOR_EVENTS_RETENTION_DAYS",
        "Events retention",
        "How long Docker events are kept (at most 10 000 in any case).",
        "collector",
        "int",
        unit="days",
    ),
    Field(
        "COLLECTOR_HISTORY_MINUTES",
        "Metrics history",
        "Charts on the container page: how long the points are kept (up to 1440 = 24 hours, 0 = off).",
        "collector",
        "int",
        unit="min",
        minimum=0,
    ),
    Field(
        "COLLECTOR_LOG_LEVEL",
        "Collector log level",
        "DEBUG adds one summary line per container to every pass.",
        "collector",
        "choice",
        ("DEBUG", "INFO", "WARNING", "ERROR"),
    ),
)
FIELDS_BY_KEY = {f.key: f for f in FIELDS}
DASHBOARD_KEYS = tuple(f.key for f in FIELDS if f.service == "dashboard")


@dataclass(frozen=True)
class DashboardSettings:
    """The dashboard's effective settings (environment + saved web values)."""

    refresh_seconds: int
    stale_after_seconds: int
    theme: str
    env: Dict[str, Optional[str]] = field(default_factory=dict)
    overrides: Dict[str, str] = field(default_factory=dict)  # applied web values
    ignored: Dict[str, str] = field(default_factory=dict)  # saved web values that do not fit
    error: Optional[str] = None  # why they are ignored

    def display(self) -> Dict[str, str]:
        return {
            "DASHBOARD_REFRESH_SECONDS": str(self.refresh_seconds),
            "DASHBOARD_STALE_AFTER_SECONDS": str(self.stale_after_seconds),
            "DASHBOARD_THEME": self.theme,
        }


def _build(values: Mapping[str, str]) -> Tuple[int, int, str]:
    """The start-up getters on environment-like values (raises ValueError)."""
    return (
        config.get_refresh_seconds(values),
        config.get_stale_after_seconds(values),
        config.get_theme(values),
    )


# Errors already logged, so a broken saved value is not logged on every page view
_logged_errors: set = set()


def load_dashboard_settings(
    db_path: Optional[Path] = None, env: Optional[Mapping[str, str]] = None
) -> DashboardSettings:
    """Environment with the values saved on the Settings page on top."""
    env = os.environ if env is None else env
    saved = db.fetch_ui_settings(db_path or config.get_db_path())
    overrides = {k: v for k, v in saved.items() if k in DASHBOARD_KEYS}
    env_values = {key: (env.get(key, "").strip() or None) for key in DASHBOARD_KEYS}
    ignored: Dict[str, str] = {}
    try:
        values = _build({**env, **overrides})
        error = None
    except ValueError as exc:
        ignored = overrides
        error = (
            f"Dashboard values saved on the Settings page are ignored: {exc}. "
            "The .env values apply; change or reset the setting to fix it."
        )
        if error not in _logged_errors:
            _logged_errors.add(error)
            logger.error("Saved dashboard settings ignored, using the environment values: %s", exc)
        overrides = {}
        values = _build(env)
    return DashboardSettings(*values, env=env_values, overrides=overrides, ignored=ignored, error=error)


def _source(key: str, env_value: Optional[str], overrides: Mapping[str, str]) -> str:
    if key in overrides:
        return "ui"
    return "env" if env_value else "default"


def page_fields(
    dashboard: DashboardSettings, collector_status: Optional[Dict[str, Any]]
) -> List[Dict[str, Any]]:
    """
    Every setting with what the page needs: effective value, .env value, saved
    web value and source. Collector settings are unavailable (None value) until
    the collector has published its status.
    """
    effective = dashboard.display()
    collector_fields = (collector_status or {}).get("fields") or {}
    result = []
    for f in FIELDS:
        if f.service == "dashboard":
            env_value = dashboard.env.get(f.key)
            item = {
                "value": effective[f.key],
                "env": env_value,
                "ui": dashboard.overrides.get(f.key),
                "source": _source(f.key, env_value, dashboard.overrides),
                "ignored": dashboard.ignored.get(f.key),
            }
        else:
            published = collector_fields.get(f.key)
            item = published if isinstance(published, dict) else {"value": None, "env": None, "ui": None}
            item = {**item, "source": item.get("source") or "unknown"}
        result.append({"field": f, **item})
    return result


# --- Requests to the collector ------------------------------------------------------------


def settings_dir(trigger_dir: Path) -> Path:
    return trigger_dir / SETTINGS_SUBDIR


def check_changes(changes: Any) -> Dict[str, Optional[str]]:
    """
    Validate the changes sent by the page; raises ValueError with a message for
    the page. Dashboard values are checked with the start-up rules here already
    (quick feedback); every value is checked again by the collector before saving.
    """
    if not isinstance(changes, dict) or not changes:
        raise ValueError("No changes")
    result: Dict[str, Optional[str]] = {}
    for key, value in changes.items():
        if key not in FIELDS_BY_KEY:
            raise ValueError(f"{key} cannot be changed on the Settings page")
        if value is None:
            result[key] = None
            continue
        if not isinstance(value, str) or not value.strip() or len(value.strip()) > MAX_VALUE_LENGTH:
            raise ValueError(f"{key}: enter a value or use Reset")
        value = value.strip()
        if key in DASHBOARD_KEYS:
            _build({key: value})
        result[key] = value
    return result


def pending_count(directory: Path, now: Optional[float] = None) -> int:
    """Requests the collector has not picked up yet (stale ones are not counted)."""
    now = time.time() if now is None else now
    count = 0
    for path in directory.glob("*.request"):
        try:
            if now - path.stat().st_mtime < REQUEST_TTL_SECONDS:
                count += 1
        except FileNotFoundError:
            pass  # the collector just picked it up
    return count


def create_request(trigger_dir: Path, changes: Mapping[str, Optional[str]]) -> Optional[str]:
    """Write a settings request for the collector; returns its id, or None if too many are pending."""
    directory = settings_dir(trigger_dir)
    directory.mkdir(parents=True, exist_ok=True)
    if pending_count(directory) >= MAX_PENDING_REQUESTS:
        return None
    request_id = secrets.token_hex(16)
    # Temporary name first: the collector only reads *.request files, never a half-written one
    tmp = directory / f"{request_id}.tmp"
    tmp.write_text(json.dumps({"changes": dict(changes)}), encoding="utf-8")
    os.replace(tmp, directory / f"{request_id}.request")
    return request_id


def take_result(trigger_dir: Path, request_id: str) -> Tuple[str, str]:
    """
    State of one request: ("pending", ""), ("ok", ""), ("error", message) or
    ("unknown", ""). A finished result is deleted: it is shown once.
    """
    if not REQUEST_ID_RE.match(request_id):
        return "unknown", ""
    directory = settings_dir(trigger_dir)
    result_path = directory / f"{request_id}.json"
    try:
        result = json.loads(result_path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        if (directory / f"{request_id}.request").exists():
            return "pending", ""
        return "unknown", ""
    except ValueError:
        result = {"status": "error", "message": "Invalid result from the collector"}
    result_path.unlink(missing_ok=True)
    if isinstance(result, dict) and result.get("status") == "ok":
        return "ok", ""
    message = result.get("message") if isinstance(result, dict) else None
    return "error", str(message or "Unknown error")
