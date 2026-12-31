"""
Read-only SQLite access for the dashboard.

The collector is the only writer. The dashboard opens the file with
`mode=ro`, so even a bug here cannot modify the data.
"""

from __future__ import annotations

import json
import logging
import sqlite3
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)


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
    health_log, health_failing_streak,
    net_rx_bytes, net_tx_bytes, block_read_bytes, block_write_bytes, pids, pids_limit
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
    rows = _fetch_rows(db_path, SELECT_ALL)
    return None if rows is None else [_decode(r) for r in rows]


def _fetch_rows(
    db_path: Path, sql: str, params: Optional[Dict[str, Any]] = None
) -> Optional[List[sqlite3.Row]]:
    """
    Run a constant SELECT with parameters; None if there is nothing to read: the
    file, table or column does not exist yet (collector not started or not
    upgraded, normal at first start), or the query failed, e.g. because the
    database stayed locked. A failure is logged, or it would look like "no data".
    """
    if not db_path.exists():
        return None
    conn = _connect_read_only(db_path)
    try:
        return conn.execute(sql, params or {}).fetchall()
    except sqlite3.OperationalError as exc:
        # SQLite has one error code for all of these, only the message tells them apart
        if not str(exc).startswith(("no such table", "no such column")):
            logger.warning("Could not read the database: %s", exc)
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
    rows = _fetch_rows(db_path, "SELECT value FROM app_status WHERE key = :key", {"key": key})
    if not rows:
        return None
    try:
        value = json.loads(rows[0]["value"])
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


# --- Docker events (written by the collector's events thread) ---------------------

# One constant statement per query; a filter that is NULL matches everything
SELECT_EVENTS = """
    SELECT time_nano, time, container_id, container_name, image, compose_project,
           action, exit_code, signal, health
    FROM events
    WHERE (:container_id IS NULL OR container_id = :container_id)
      AND (:container IS NULL OR container_name = :container)
      AND (:action IS NULL OR action = :action)
      AND time_nano >= :since_nano
    ORDER BY time_nano DESC, id DESC
    LIMIT :limit
"""
COUNT_EVENTS = """
    SELECT COUNT(*) AS n
    FROM events
    WHERE (:container_id IS NULL OR container_id = :container_id)
      AND (:container IS NULL OR container_name = :container)
      AND (:action IS NULL OR action = :action)
      AND time_nano >= :since_nano
"""
EVENT_CONTAINER_NAMES = (
    "SELECT DISTINCT container_name FROM events "
    "WHERE container_name IS NOT NULL AND time_nano >= :since_nano ORDER BY container_name"
)
EVENTS_BY_ACTION = "SELECT action, COUNT(*) AS n FROM events WHERE time_nano >= :since_nano GROUP BY action"


def _event_params(
    container_id: Optional[str], container: Optional[str], action: Optional[str], since_nano: int
) -> Dict[str, Any]:
    return {"container_id": container_id, "container": container, "action": action, "since_nano": since_nano}


def fetch_events(
    db_path: Path,
    *,
    container_id: Optional[str] = None,
    container: Optional[str] = None,
    action: Optional[str] = None,
    since_nano: int = 0,
    limit: int = 500,
) -> Optional[List[Dict[str, Any]]]:
    """Newest events matching the filters; None before the collector created the table."""
    params = {**_event_params(container_id, container, action, since_nano), "limit": limit}
    rows = _fetch_rows(db_path, SELECT_EVENTS, params)
    return None if rows is None else [dict(r) for r in rows]


def count_events(
    db_path: Path,
    *,
    container_id: Optional[str] = None,
    container: Optional[str] = None,
    action: Optional[str] = None,
    since_nano: int = 0,
) -> int:
    """Number of events matching the filters (0 without the table)."""
    rows = _fetch_rows(db_path, COUNT_EVENTS, _event_params(container_id, container, action, since_nano))
    return rows[0]["n"] if rows else 0


def fetch_event_container_names(db_path: Path, since_nano: int = 0) -> List[str]:
    """Container names that have events in the period (for the filter list)."""
    rows = _fetch_rows(db_path, EVENT_CONTAINER_NAMES, {"since_nano": since_nano})
    return [r["container_name"] for r in rows or []]


def count_events_by_action(db_path: Path, since_nano: int) -> Optional[Dict[str, int]]:
    """Events per action since the given time; None before the collector created the table."""
    rows = _fetch_rows(db_path, EVENTS_BY_ACTION, {"since_nano": since_nano})
    return None if rows is None else {r["action"]: r["n"] for r in rows}


# --- Metrics history (written by the collector on every pass) ---------------------

SELECT_HISTORY = """
    SELECT time_ms, running, started_at, cpu_percent, mem_usage_bytes,
           net_rx_bytes, net_tx_bytes, block_read_bytes, block_write_bytes, pids
    FROM metrics_history
    WHERE container_id = :container_id AND time_ms >= :since_ms
    ORDER BY time_ms
"""


def fetch_history(db_path: Path, container_id: str, since_ms: int) -> Optional[List[Dict[str, Any]]]:
    """A container's points, oldest first; None before the collector created the table."""
    rows = _fetch_rows(db_path, SELECT_HISTORY, {"container_id": container_id, "since_ms": since_ms})
    return None if rows is None else [dict(r) for r in rows]
