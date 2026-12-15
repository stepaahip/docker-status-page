"""
Read-only SQLite access for the dashboard.

The collector is the only writer. The dashboard opens the file with
`mode=ro`, so even a bug here cannot modify the data.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any, Dict, List, Optional


def _connect_read_only(db_path: Path) -> sqlite3.Connection:
    # mode=ro can only be passed in the URI form ("file:///path?mode=ro");
    # as_uri() escapes special characters in the path
    conn = sqlite3.connect(f"{db_path.resolve().as_uri()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


# Columns read by the dashboard (labels are shown: the owner decided to
# display them in full on this trusted, localhost-only dashboard)
COLUMNS = """
    id, name, image, status, created_at, started_at,
    labels, networks, mounts, is_compose, compose_project, compose_service,
    cpu_percent, mem_usage_bytes, mem_limit_bytes, mem_percent,
    size_rw_bytes, size_root_fs_bytes, last_seen_at,
    health, exit_code, finished_at, restart_count, oom_killed, ports, image_id,
    health_log, health_failing_streak
"""
SELECT_ALL = "SELECT" + COLUMNS + "FROM containers ORDER BY name"


def _decode(row: sqlite3.Row) -> Dict[str, Any]:
    """Container row -> dict with JSON columns decoded and 0/1 turned into bools."""
    item = dict(row)
    item["labels"] = json.loads(item["labels"])
    item["networks"] = json.loads(item["networks"])
    item["mounts"] = json.loads(item["mounts"])
    item["ports"] = json.loads(item["ports"])
    item["health_log"] = json.loads(item["health_log"])
    item["oom_killed"] = bool(item["oom_killed"])
    item["is_compose"] = bool(item["is_compose"])
    return item


def fetch_containers(db_path: Path) -> Optional[List[Dict[str, Any]]]:
    """
    Return all container rows sorted by name, or None if there is no data
    yet (the collector has not created the database or table, or has not
    upgraded the schema yet).
    """
    if not db_path.exists():
        return None

    conn = _connect_read_only(db_path)
    try:
        rows = conn.execute(SELECT_ALL).fetchall()
    except sqlite3.OperationalError:
        # "no such table" / "no such column": collector not started or not upgraded
        return None
    finally:
        conn.close()
    return [_decode(r) for r in rows]


def _fetch_rows(db_path: Path, sql: str) -> Optional[List[sqlite3.Row]]:
    """Run a constant SELECT; None if the file or table does not exist yet."""
    if not db_path.exists():
        return None
    conn = _connect_read_only(db_path)
    try:
        return conn.execute(sql).fetchall()
    except sqlite3.OperationalError:
        return None
    finally:
        conn.close()


def fetch_images(db_path: Path) -> Optional[List[Dict[str, Any]]]:
    """All image rows, or None if the collector has not created the table yet."""
    rows = _fetch_rows(
        db_path,
        "SELECT id, tags, digests, created_at, size_bytes, labels, architecture, os, "
        "command, working_dir, last_seen_at "
        "FROM images",
    )
    if rows is None:
        return None
    result = []
    for r in rows:
        item = dict(r)
        for key in ("tags", "digests", "labels"):
            item[key] = json.loads(item[key])
        result.append(item)
    return result


def fetch_volumes(db_path: Path) -> Optional[List[Dict[str, Any]]]:
    """All volume rows, or None if the collector has not created the table yet."""
    rows = _fetch_rows(
        db_path,
        "SELECT name, driver, scope, created_at, labels, options, anonymous, compose_project, "
        "last_seen_at, size_bytes, size_measured_at FROM volumes",
    )
    if rows is None:
        return None
    result = []
    for r in rows:
        item = dict(r)
        item["labels"] = json.loads(item["labels"])
        item["options"] = json.loads(item["options"])
        item["anonymous"] = bool(item["anonymous"])
        result.append(item)
    return result


def fetch_networks(db_path: Path) -> Optional[List[Dict[str, Any]]]:
    """All network rows, or None if the collector has not created the table yet."""
    rows = _fetch_rows(
        db_path,
        "SELECT id, name, driver, scope, created_at, internal, attachable, ingress, enable_ipv4, "
        "enable_ipv6, ipam_driver, subnets, options, labels, containers, compose_project, last_seen_at "
        "FROM networks",
    )
    if rows is None:
        return None
    result = []
    for r in rows:
        item = dict(r)
        for key in ("subnets", "options", "labels", "containers"):
            item[key] = json.loads(item[key])
        for key in ("internal", "attachable", "ingress", "enable_ipv4", "enable_ipv6"):
            item[key] = bool(item[key])
        result.append(item)
    return result


def fetch_host_usage(db_path: Path) -> Dict[str, Dict[str, Any]]:
    """
    Host-wide values from `docker system df`, e.g.
    {"image_layers_bytes": {"value": 123, "measured_at": "..."}}.
    Empty if not measured yet (or sizes are disabled in the collector).
    """
    rows = _fetch_rows(db_path, "SELECT key, value, measured_at FROM host_usage")
    return {r["key"]: {"value": r["value"], "measured_at": r["measured_at"]} for r in rows or []}


def fetch_ui_settings(db_path: Path) -> Dict[str, str]:
    """Values saved on the Settings page ({variable name: value}); empty if there are none yet."""
    rows = _fetch_rows(db_path, "SELECT key, value FROM ui_settings")
    return {r["key"]: r["value"] for r in rows or []}


def fetch_app_status(db_path: Path, key: str) -> Optional[Dict[str, Any]]:
    """A JSON document published by the collector (e.g. "settings"), or None if there is none."""
    if not db_path.exists():
        return None
    conn = _connect_read_only(db_path)
    try:
        row = conn.execute("SELECT value FROM app_status WHERE key = ?", (key,)).fetchone()
    except sqlite3.OperationalError:
        return None  # older collector without the table
    finally:
        conn.close()
    if row is None:
        return None
    try:
        value = json.loads(row["value"])
    except ValueError:
        return None
    return value if isinstance(value, dict) else None
