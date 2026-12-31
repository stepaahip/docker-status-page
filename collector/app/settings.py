"""
Settings changed on the dashboard's Settings page.

Model: the environment (.env) is the base, web values are overrides.
- Start values come from environment variables.
- A value saved on the page overrides the variable with the same name. It is
  stored in the `ui_settings` table, so it survives restarts and upgrades.
- Only EDITABLE_KEYS can be changed on the page. Infrastructure and security
  settings (paths, workers, COLLECTOR_INSPECT_SHOW_SECRETS, allowed host names)
  stay in .env.
- The effective settings are built by the same getters as at start, from
  `{**environment, **overrides}`: a web value is checked by exactly the same
  rules as the environment variable, there is no second set of rules.

Protocol (shared with frontend/app/settings.py), files in `<trigger dir>/settings/`:
1. dashboard writes `<id>.request`: {"changes": {"KEY": "value" | null}};
   null = "Reset to .env" (the override is removed);
2. collector builds the new settings; if they are invalid it rejects the whole
   request, otherwise it saves the overrides, applies them at once (no restart),
   logs every change as "old -> new", writes `<id>.json` ({"status": "ok"} or
   {"status": "error", "message": "..."}) and deletes the request;
3. dashboard reads the result once and deletes it.

The collector cannot see the dashboard's environment: DASHBOARD_* overrides are
only checked here (same rules) and stored; the dashboard applies them itself.

After every change and at start the collector publishes the `settings` status
(app_status table): for each collector setting the effective value, the
environment value and the source ("ui", "env" or "default").

At start, saved collector overrides that no longer fit the environment (e.g.
after an upgrade with stricter rules) are all ignored: the collector logs an
ERROR, keeps running with the environment values and the Settings page shows
the reason. Saved DASHBOARD_* values are the dashboard's business: it checks
them itself when it loads them.
"""

from __future__ import annotations

import json
import logging
import os
import re
import sqlite3
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Mapping, Optional

from app import config, db

logger = logging.getLogger(__name__)

SETTINGS_SUBDIR = "settings"

# Applied by the collector
COLLECTOR_KEYS = (
    "COLLECTOR_INTERVAL_SECONDS",
    "COLLECTOR_LOG_LEVEL",
    "COLLECTOR_COLLECT_SIZE",
    "COLLECTOR_DISK_USAGE_INTERVAL_SECONDS",
    "COLLECTOR_LOGS_MAX_MB",
    "COLLECTOR_EVENTS_RETENTION_DAYS",
    "COLLECTOR_HISTORY_MINUTES",
)
# Applied by the dashboard (only checked and stored here)
DASHBOARD_KEYS = (
    "DASHBOARD_REFRESH_SECONDS",
    "DASHBOARD_STALE_AFTER_SECONDS",
    "DASHBOARD_THEME",
)
EDITABLE_KEYS = COLLECTOR_KEYS + DASHBOARD_KEYS

# A value is a number, a word or true/false: anything longer is not a setting
MAX_VALUE_LENGTH = 32
# Letters, digits and a few signs only: no control characters or markup
VALUE_RE = re.compile(r"^[A-Za-z0-9_.:-]+$")
# 32 hex characters = the dashboard's secrets.token_hex(16)
REQUEST_ID_RE = re.compile(r"^[0-9a-f]{32}$")
# Requests older than this are dropped (e.g. queued while the collector was down)
REQUEST_TTL_SECONDS = 120
# Results the dashboard did not pick up (tab closed) are removed after this
RESULT_TTL_SECONDS = 300


@dataclass(frozen=True)
class RuntimeSettings:
    """The collector settings that can change while it runs."""

    interval_seconds: int
    log_level: str
    collect_size: bool
    disk_usage_interval_seconds: int
    logs_max_mb: int
    events_retention_days: int
    history_minutes: int

    @property
    def logs_max_bytes(self) -> int:
        return self.logs_max_mb * 1024 * 1024

    def display(self) -> Dict[str, str]:
        """Effective values as text, by environment variable name (Settings page, change log)."""
        return {
            "COLLECTOR_INTERVAL_SECONDS": str(self.interval_seconds),
            "COLLECTOR_LOG_LEVEL": self.log_level,
            "COLLECTOR_COLLECT_SIZE": "true" if self.collect_size else "false",
            "COLLECTOR_DISK_USAGE_INTERVAL_SECONDS": str(self.disk_usage_interval_seconds),
            "COLLECTOR_LOGS_MAX_MB": str(self.logs_max_mb),
            "COLLECTOR_EVENTS_RETENTION_DAYS": str(self.events_retention_days),
            "COLLECTOR_HISTORY_MINUTES": str(self.history_minutes),
        }


def load_runtime(values: Mapping[str, str]) -> RuntimeSettings:
    """Build the settings from environment-like values; raises ValueError like at start."""
    return RuntimeSettings(
        interval_seconds=config.get_interval_seconds(values),
        log_level=config.get_log_level(values),
        collect_size=config.get_collect_size(values),
        disk_usage_interval_seconds=config.get_disk_usage_interval_seconds(values),
        logs_max_mb=config.get_logs_max_mb(values),
        events_retention_days=config.get_events_retention_days(values),
        history_minutes=config.get_history_minutes(values),
    )


def check_overrides(env: Mapping[str, str], overrides: Mapping[str, str]) -> RuntimeSettings:
    """
    Settings that would result from these overrides on top of the environment.
    Raises ValueError (with a message for the Settings page) if any value is invalid.
    """
    for key, value in overrides.items():
        if key not in EDITABLE_KEYS:
            raise ValueError(f"{key} cannot be changed on the Settings page")
        if key in DASHBOARD_KEYS:
            config.check_dashboard_setting(key, value)
    collector_overrides = {k: v for k, v in overrides.items() if k in COLLECTOR_KEYS}
    return load_runtime({**env, **collector_overrides})


def source_of(key: str, env: Mapping[str, str], overrides: Mapping[str, str]) -> str:
    """Where the effective value comes from: "ui", "env" or "default"."""
    if key in overrides:
        return "ui"
    if env.get(key, "").strip() != "":
        return "env"
    return "default"


def parse_request(path: Path) -> Optional[Dict[str, Optional[str]]]:
    """
    Read and validate one request file: {"changes": {key: value or None}}.
    Returns the changes, or None if the file is invalid. Values are not checked
    against the setting rules here; check_overrides() does that.
    """
    if not REQUEST_ID_RE.match(path.name.removesuffix(".request")):
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError, ValueError:
        return None
    changes = data.get("changes") if isinstance(data, dict) else None
    if not isinstance(changes, dict) or not changes:
        return None
    result: Dict[str, Optional[str]] = {}
    for key, value in changes.items():
        if key not in EDITABLE_KEYS:
            return None
        if value is None:
            result[key] = None
            continue
        if not isinstance(value, str):
            return None
        value = value.strip()
        if not (0 < len(value) <= MAX_VALUE_LENGTH) or not VALUE_RE.match(value):
            return None
        result[key] = value
    return result


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _write_result(directory: Path, request_id: str, result: dict) -> None:
    """Write under a temporary name first, so the dashboard never reads a partial file."""
    tmp = directory / f"{request_id}.json.part"
    tmp.write_text(json.dumps(result), encoding="utf-8")
    os.replace(tmp, directory / f"{request_id}.json")


class SettingsManager:
    """
    The collector's current settings and the Settings page requests.

    Used from the main thread (requests are handled between passes, where the
    database is written anyway). Other threads only read `current`; replacing
    the whole frozen object is atomic, so they always see a consistent set.
    """

    def __init__(self, conn: sqlite3.Connection, env: Mapping[str, str], trigger_dir: Path) -> None:
        self.conn = conn
        self.env = dict(env)
        self.directory = trigger_dir / SETTINGS_SUBDIR
        # Raises at start if the environment itself is invalid (as before)
        self.current = load_runtime(self.env)
        self.overrides: Dict[str, str] = {}  # applied web values
        self.ignored: Dict[str, str] = {}  # saved web values that did not fit at start
        self.error: Optional[str] = None  # why they are ignored
        self.read_only = {
            "COLLECTOR_MAX_WORKERS": str(config.get_max_workers()),
            "COLLECTOR_INSPECT_SHOW_SECRETS": "true" if config.get_inspect_show_secrets() else "false",
        }

    def load_saved(self) -> None:
        """At start: apply the saved web values, or ignore all of them if they no longer fit."""
        saved = {k: v for k, v in db.fetch_ui_settings(self.conn).items() if k in COLLECTOR_KEYS}
        try:
            self.current = check_overrides(self.env, saved)
            self.overrides = saved
        except ValueError as exc:
            self.error = (
                f"Collector values saved on the Settings page are ignored: {exc}. "
                "The .env values apply; change or reset the setting to fix it."
            )
            self.ignored = saved
            logger.error("Saved settings ignored, using the environment values: %s", exc)
        if self.overrides:
            logger.info("Settings from the dashboard applied: %s", ", ".join(sorted(self.overrides)))
        self.publish()

    def status(self) -> Dict[str, Any]:
        """What the Settings page shows for the collector settings."""
        effective = self.current.display()
        fields = {
            key: {
                "value": effective[key],
                "env": self.env.get(key, "").strip() or None,
                "ui": self.overrides.get(key),
                "source": source_of(key, self.env, self.overrides),
                "ignored": self.ignored.get(key),
            }
            for key in COLLECTOR_KEYS
        }
        return {"fields": fields, "read_only": self.read_only, "error": self.error}

    def publish(self) -> None:
        with self.conn:
            db.save_app_status(self.conn, "settings", self.status(), _now())

    def apply(self, changes: Mapping[str, Optional[str]]) -> RuntimeSettings:
        """
        Check, save and apply one set of changes. Raises ValueError (nothing is
        saved) if the result would be invalid.
        """
        # Start from the saved values, not only the applied ones: if they were
        # ignored at start, a change must fix them, not silently drop them.
        # All saved values are checked, so an invalid dashboard value is never stored.
        base = db.fetch_ui_settings(self.conn)
        all_overrides = {k: v for k, v in {**base, **changes}.items() if v is not None}
        new = check_overrides(self.env, all_overrides)
        new_overrides = {k: v for k, v in all_overrides.items() if k in COLLECTOR_KEYS}

        old_display, new_display = self.current.display(), new.display()
        with self.conn:
            db.save_ui_settings(self.conn, dict(changes), _now())
        self.current, self.overrides, self.ignored, self.error = new, new_overrides, {}, None
        logging.getLogger().setLevel(new.log_level)
        self.publish()

        for key in sorted(changes):
            if key in COLLECTOR_KEYS:
                old, value = old_display[key], new_display[key]
            else:
                old = base.get(key, ".env")
                value = all_overrides.get(key, ".env")
            if old != value:
                logger.warning("Setting changed on the dashboard: %s: %s -> %s", key, old, value)
        return new

    def handle(self, path: Path) -> bool:
        """Serve one request file and delete it. Returns True if settings changed."""
        request_id = path.name.removesuffix(".request")
        changes = parse_request(path)
        try:
            if changes is None:
                logger.warning("Ignoring invalid settings request %s", path.name)
                return False
            try:
                self.apply(changes)
            except ValueError as exc:
                logger.warning("Settings change rejected: %s", exc)
                _write_result(self.directory, request_id, {"status": "error", "message": str(exc)})
                return False
            _write_result(self.directory, request_id, {"status": "ok"})
            return True
        finally:
            path.unlink(missing_ok=True)

    def process_requests(self) -> bool:
        """Handle all waiting requests (oldest first). Returns True if settings changed."""
        try:
            self.directory.mkdir(parents=True, exist_ok=True)
            requests = sorted(self.directory.glob("*.request"), key=lambda p: p.stat().st_mtime)
        except OSError:
            return False  # a file disappeared between glob() and stat(): next time
        changed = False
        for path in requests:
            changed = self.handle(path) or changed
        self.cleanup()
        return changed

    def cleanup(self, now: Optional[float] = None) -> None:
        """Delete stale requests and results nobody picked up."""
        now = time.time() if now is None else now
        for path in self.directory.iterdir():
            ttl = REQUEST_TTL_SECONDS if path.suffix == ".request" else RESULT_TTL_SECONDS
            try:
                if now - path.stat().st_mtime > ttl:
                    path.unlink()
            except FileNotFoundError:
                pass  # the dashboard deleted it in the meantime
