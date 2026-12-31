"""
All SQLite access for the collector.

Storage model: one row per container ID (and per image ID, volume name, network ID)
holding its latest snapshot. Every collector run writes rows with the same
`last_seen_at` timestamp; rows that were not refreshed in a run belong to
objects removed from Docker. The small `host_usage` table keeps host-wide
values from `docker system df`.

Two tables keep more than the latest state, both limited in time and rows:
`events` and `metrics_history` (points for the charts on the container page).

All statements are constants with `?` / `:name` placeholders: values are
never formatted into the SQL text.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from app.models import (
    ContainerEvent,
    ContainerSnapshot,
    DiskUsage,
    ImageSnapshot,
    NetworkSnapshot,
    VolumeSnapshot,
)

SCHEMA = """
CREATE TABLE IF NOT EXISTS containers (
    id               TEXT PRIMARY KEY,
    name             TEXT NOT NULL,
    image            TEXT,
    status           TEXT,
    created_at       TEXT,
    started_at       TEXT,
    labels           TEXT NOT NULL,   -- JSON object
    networks         TEXT NOT NULL,   -- JSON array
    is_compose       INTEGER NOT NULL,
    compose_project  TEXT,
    compose_service  TEXT,
    cpu_percent      REAL,            -- NULL = unavailable, not 0
    mem_usage_bytes  INTEGER,
    mem_limit_bytes  INTEGER,
    mem_percent      REAL,
    last_seen_at     TEXT NOT NULL,   -- ISO 8601 UTC
    mounts              TEXT NOT NULL DEFAULT '[]',  -- JSON array
    size_rw_bytes       INTEGER,
    size_root_fs_bytes  INTEGER,
    health          TEXT,
    exit_code       INTEGER,
    finished_at     TEXT,
    restart_count   INTEGER NOT NULL DEFAULT 0,
    oom_killed      INTEGER NOT NULL DEFAULT 0,
    ports           TEXT NOT NULL DEFAULT '[]',  -- JSON array
    image_id        TEXT,            -- "sha256:...", links to images.id
    health_log      TEXT NOT NULL DEFAULT '[]',  -- JSON array, last healthcheck results
    health_failing_streak INTEGER NOT NULL DEFAULT 0,
    net_rx_bytes      INTEGER,        -- totals since start; NULL = unknown
    net_tx_bytes      INTEGER,
    block_read_bytes  INTEGER,
    block_write_bytes INTEGER,
    pids              INTEGER,
    pids_limit        INTEGER         -- NULL = no limit
)
"""

IMAGES_SCHEMA = """
CREATE TABLE IF NOT EXISTS images (
    id            TEXT PRIMARY KEY,  -- "sha256:..."
    tags          TEXT NOT NULL,     -- JSON array, empty = dangling
    digests       TEXT NOT NULL,     -- JSON array
    created_at    TEXT,
    size_bytes    INTEGER,
    labels        TEXT NOT NULL,     -- JSON object
    architecture  TEXT,
    os            TEXT,
    last_seen_at  TEXT NOT NULL,
    command       TEXT,              -- ENTRYPOINT + CMD; NULL = not inspected yet
    working_dir   TEXT
)
"""

VOLUMES_SCHEMA = """
CREATE TABLE IF NOT EXISTS volumes (
    name             TEXT PRIMARY KEY,
    driver           TEXT,
    scope            TEXT,
    created_at       TEXT,
    labels           TEXT NOT NULL,     -- JSON object
    options          TEXT NOT NULL,     -- JSON object, secrets masked
    anonymous        INTEGER NOT NULL,
    compose_project  TEXT,
    last_seen_at     TEXT NOT NULL,
    size_bytes       INTEGER,           -- from `docker system df`, NULL = not measured
    size_measured_at TEXT
)
"""

NETWORKS_SCHEMA = """
CREATE TABLE IF NOT EXISTS networks (
    id               TEXT PRIMARY KEY,
    name             TEXT NOT NULL,
    driver           TEXT,
    scope            TEXT,
    created_at       TEXT,
    internal         INTEGER NOT NULL,
    attachable       INTEGER NOT NULL,
    ingress          INTEGER NOT NULL,
    enable_ipv4      INTEGER NOT NULL,
    enable_ipv6      INTEGER NOT NULL,
    ipam_driver      TEXT,
    subnets          TEXT NOT NULL,     -- JSON array of subnet objects
    options          TEXT NOT NULL,     -- JSON object, secrets masked
    labels           TEXT NOT NULL,     -- JSON object
    containers       TEXT NOT NULL,     -- JSON array: endpoints of running containers
    compose_project  TEXT,
    last_seen_at     TEXT NOT NULL
)
"""

# Host-wide values measured by `docker system df`, e.g. image_layers_bytes
HOST_USAGE_SCHEMA = """
CREATE TABLE IF NOT EXISTS host_usage (
    key          TEXT PRIMARY KEY,
    value        INTEGER,
    measured_at  TEXT NOT NULL
)
"""

# Values changed on the dashboard's Settings page. They override the environment
# variable with the same name (see app/settings.py); a missing row = the
# environment value (or the default) applies.
UI_SETTINGS_SCHEMA = """
CREATE TABLE IF NOT EXISTS ui_settings (
    key         TEXT PRIMARY KEY,   -- environment variable name, e.g. COLLECTOR_INTERVAL_SECONDS
    value       TEXT NOT NULL,
    updated_at  TEXT NOT NULL
)
"""

# Small JSON documents the collector publishes for the dashboard, e.g. "settings":
# the effective value and source of every setting, and why saved values were ignored
APP_STATUS_SCHEMA = """
CREATE TABLE IF NOT EXISTS app_status (
    key         TEXT PRIMARY KEY,
    value       TEXT NOT NULL,      -- JSON
    updated_at  TEXT NOT NULL
)
"""

# Docker container events (written by the events thread, see events.py). Only a
# few fields of each event: no labels, no environment.
EVENTS_SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
    id               INTEGER PRIMARY KEY,
    time_nano        INTEGER NOT NULL,  -- Docker's timeNano
    time             TEXT NOT NULL,     -- ISO 8601 UTC
    container_id     TEXT NOT NULL,
    container_name   TEXT,
    image            TEXT,
    compose_project  TEXT,
    action           TEXT NOT NULL,     -- create, start, die, oom, kill, restart, health_status, destroy
    exit_code        INTEGER,           -- die
    signal           TEXT,              -- kill
    health           TEXT,              -- health_status
    -- The stream is resumed from the last stored event, which arrives again: ignore it
    UNIQUE (time_nano, container_id, action)
)
"""
EVENTS_INDEXES = (
    "CREATE INDEX IF NOT EXISTS events_by_time ON events (time_nano)",
    "CREATE INDEX IF NOT EXISTS events_by_container ON events (container_id, time_nano)",
)

INSERT_EVENT = """
INSERT OR IGNORE INTO events (
    time_nano, time, container_id, container_name, image, compose_project,
    action, exit_code, signal, health
) VALUES (
    :time_nano, :time, :container_id, :container_name, :image, :compose_project,
    :action, :exit_code, :signal, :health
)
"""

# Points for the charts on the container page: one per container and pass. Network and
# block I/O are stored as Docker reports them, totals since the container started; the
# dashboard computes the rates. started_at tells it when these totals began again at 0.
METRICS_HISTORY_SCHEMA = """
CREATE TABLE IF NOT EXISTS metrics_history (
    container_id       TEXT NOT NULL,
    time_ms            INTEGER NOT NULL,  -- start of the pass, Unix time in milliseconds
    running            INTEGER NOT NULL,  -- 0 = stopped: the charts show 0, not "unknown"
    started_at         TEXT,
    cpu_percent        REAL,              -- NULL = unknown
    mem_usage_bytes    INTEGER,
    net_rx_bytes       INTEGER,
    net_tx_bytes       INTEGER,
    block_read_bytes   INTEGER,
    block_write_bytes  INTEGER,
    pids               INTEGER,
    PRIMARY KEY (container_id, time_ms)
) WITHOUT ROWID
"""
METRICS_HISTORY_INDEX = "CREATE INDEX IF NOT EXISTS metrics_history_by_time ON metrics_history (time_ms)"
# About 20 MB: 24 hours of 60 containers at the default interval
MAX_HISTORY_ROWS = 200_000
# A paused container still holds its memory, but Docker gives no stats for it: unknown, not 0
RUNNING_STATES = ("running", "paused")

INSERT_HISTORY_POINT = """
INSERT OR REPLACE INTO metrics_history (
    container_id, time_ms, running, started_at, cpu_percent, mem_usage_bytes,
    net_rx_bytes, net_tx_bytes, block_read_bytes, block_write_bytes, pids
) VALUES (
    :id, :time_ms, :running, :started_at, :cpu_percent, :mem_usage_bytes,
    :net_rx_bytes, :net_tx_bytes, :block_read_bytes, :block_write_bytes, :pids
)
"""

# Schema upgrades. CREATE TABLE IF NOT EXISTS does nothing for a table that
# already exists, so columns added in later versions are created with
# ALTER TABLE on start-up and existing databases keep their data.
# The statements are constants, not user input.

# Images and volumes tables: columns added after the tables were introduced
ADDED_TABLE_COLUMNS = {
    "images": {
        "command": "ALTER TABLE images ADD COLUMN command TEXT",
        "working_dir": "ALTER TABLE images ADD COLUMN working_dir TEXT",
    },
    "volumes": {
        "size_bytes": "ALTER TABLE volumes ADD COLUMN size_bytes INTEGER",
        "size_measured_at": "ALTER TABLE volumes ADD COLUMN size_measured_at TEXT",
    },
}
# PRAGMA cannot take the table name as a parameter, so one constant
# statement per table
TABLE_INFO = {
    "images": "PRAGMA table_info(images)",
    "volumes": "PRAGMA table_info(volumes)",
}

# Containers table: columns added after the first release
ADDED_COLUMNS = {
    "mounts": "ALTER TABLE containers ADD COLUMN mounts TEXT NOT NULL DEFAULT '[]'",
    "size_rw_bytes": "ALTER TABLE containers ADD COLUMN size_rw_bytes INTEGER",
    "size_root_fs_bytes": "ALTER TABLE containers ADD COLUMN size_root_fs_bytes INTEGER",
    "health": "ALTER TABLE containers ADD COLUMN health TEXT",
    "exit_code": "ALTER TABLE containers ADD COLUMN exit_code INTEGER",
    "finished_at": "ALTER TABLE containers ADD COLUMN finished_at TEXT",
    "restart_count": "ALTER TABLE containers ADD COLUMN restart_count INTEGER NOT NULL DEFAULT 0",
    "oom_killed": "ALTER TABLE containers ADD COLUMN oom_killed INTEGER NOT NULL DEFAULT 0",
    "ports": "ALTER TABLE containers ADD COLUMN ports TEXT NOT NULL DEFAULT '[]'",
    "image_id": "ALTER TABLE containers ADD COLUMN image_id TEXT",
    "health_log": "ALTER TABLE containers ADD COLUMN health_log TEXT NOT NULL DEFAULT '[]'",
    "health_failing_streak": (
        "ALTER TABLE containers ADD COLUMN health_failing_streak INTEGER NOT NULL DEFAULT 0"
    ),
    "net_rx_bytes": "ALTER TABLE containers ADD COLUMN net_rx_bytes INTEGER",
    "net_tx_bytes": "ALTER TABLE containers ADD COLUMN net_tx_bytes INTEGER",
    "block_read_bytes": "ALTER TABLE containers ADD COLUMN block_read_bytes INTEGER",
    "block_write_bytes": "ALTER TABLE containers ADD COLUMN block_write_bytes INTEGER",
    "pids": "ALTER TABLE containers ADD COLUMN pids INTEGER",
    "pids_limit": "ALTER TABLE containers ADD COLUMN pids_limit INTEGER",
}

UPSERT = """
INSERT INTO containers (
    id, name, image, status, created_at, started_at,
    labels, networks, is_compose, compose_project, compose_service,
    cpu_percent, mem_usage_bytes, mem_limit_bytes, mem_percent, last_seen_at,
    mounts, size_rw_bytes, size_root_fs_bytes,
    health, exit_code, finished_at, restart_count, oom_killed, ports, image_id,
    health_log, health_failing_streak,
    net_rx_bytes, net_tx_bytes, block_read_bytes, block_write_bytes, pids, pids_limit
) VALUES (
    :id, :name, :image, :status, :created_at, :started_at,
    :labels, :networks, :is_compose, :compose_project, :compose_service,
    :cpu_percent, :mem_usage_bytes, :mem_limit_bytes, :mem_percent, :last_seen_at,
    :mounts, :size_rw_bytes, :size_root_fs_bytes,
    :health, :exit_code, :finished_at, :restart_count, :oom_killed, :ports, :image_id,
    :health_log, :health_failing_streak,
    :net_rx_bytes, :net_tx_bytes, :block_read_bytes, :block_write_bytes, :pids, :pids_limit
)
ON CONFLICT(id) DO UPDATE SET
    name            = excluded.name,
    image           = excluded.image,
    status          = excluded.status,
    created_at      = excluded.created_at,
    started_at      = excluded.started_at,
    labels          = excluded.labels,
    networks        = excluded.networks,
    is_compose      = excluded.is_compose,
    compose_project = excluded.compose_project,
    compose_service = excluded.compose_service,
    cpu_percent     = excluded.cpu_percent,
    mem_usage_bytes = excluded.mem_usage_bytes,
    mem_limit_bytes = excluded.mem_limit_bytes,
    mem_percent     = excluded.mem_percent,
    last_seen_at    = excluded.last_seen_at,
    mounts          = excluded.mounts,
    size_rw_bytes   = excluded.size_rw_bytes,
    size_root_fs_bytes = excluded.size_root_fs_bytes,
    health          = excluded.health,
    exit_code       = excluded.exit_code,
    finished_at     = excluded.finished_at,
    restart_count   = excluded.restart_count,
    oom_killed      = excluded.oom_killed,
    ports           = excluded.ports,
    image_id        = excluded.image_id,
    health_log      = excluded.health_log,
    health_failing_streak = excluded.health_failing_streak,
    net_rx_bytes      = excluded.net_rx_bytes,
    net_tx_bytes      = excluded.net_tx_bytes,
    block_read_bytes  = excluded.block_read_bytes,
    block_write_bytes = excluded.block_write_bytes,
    pids              = excluded.pids,
    pids_limit        = excluded.pids_limit
"""

UPSERT_IMAGE = """
INSERT INTO images (id, tags, digests, created_at, size_bytes, labels, architecture, os,
                    command, working_dir, last_seen_at)
VALUES (:id, :tags, :digests, :created_at, :size_bytes, :labels, :architecture, :os,
        :command, :working_dir, :last_seen_at)
ON CONFLICT(id) DO UPDATE SET
    tags         = excluded.tags,
    digests      = excluded.digests,
    created_at   = excluded.created_at,
    size_bytes   = excluded.size_bytes,
    labels       = excluded.labels,
    architecture = excluded.architecture,
    os           = excluded.os,
    command      = excluded.command,
    working_dir  = excluded.working_dir,
    last_seen_at = excluded.last_seen_at
"""

UPSERT_VOLUME = """
INSERT INTO volumes (
    name, driver, scope, created_at, labels, options, anonymous, compose_project, last_seen_at
)
VALUES (:name, :driver, :scope, :created_at, :labels, :options, :anonymous, :compose_project, :last_seen_at)
ON CONFLICT(name) DO UPDATE SET
    driver          = excluded.driver,
    scope           = excluded.scope,
    created_at      = excluded.created_at,
    labels          = excluded.labels,
    options         = excluded.options,
    anonymous       = excluded.anonymous,
    compose_project = excluded.compose_project,
    last_seen_at    = excluded.last_seen_at
"""

UPSERT_NETWORK = """
INSERT INTO networks (
    id, name, driver, scope, created_at, internal, attachable, ingress, enable_ipv4, enable_ipv6,
    ipam_driver, subnets, options, labels, containers, compose_project, last_seen_at
)
VALUES (
    :id, :name, :driver, :scope, :created_at, :internal, :attachable, :ingress, :enable_ipv4, :enable_ipv6,
    :ipam_driver, :subnets, :options, :labels, :containers, :compose_project, :last_seen_at
)
ON CONFLICT(id) DO UPDATE SET
    name            = excluded.name,
    driver          = excluded.driver,
    scope           = excluded.scope,
    created_at      = excluded.created_at,
    internal        = excluded.internal,
    attachable      = excluded.attachable,
    ingress         = excluded.ingress,
    enable_ipv4     = excluded.enable_ipv4,
    enable_ipv6     = excluded.enable_ipv6,
    ipam_driver     = excluded.ipam_driver,
    subnets         = excluded.subnets,
    options         = excluded.options,
    labels          = excluded.labels,
    containers      = excluded.containers,
    compose_project = excluded.compose_project,
    last_seen_at    = excluded.last_seen_at
"""

# One constant statement per table: table names cannot be query parameters
DELETE_MISSING = {
    "containers": "DELETE FROM containers WHERE last_seen_at < ?",
    "images": "DELETE FROM images WHERE last_seen_at < ?",
    "volumes": "DELETE FROM volumes WHERE last_seen_at < ?",
    "networks": "DELETE FROM networks WHERE last_seen_at < ?",
}


def connect(db_path: Path) -> sqlite3.Connection:
    """Open the database file, creating its parent directory if needed."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row  # access columns by name
    return conn


def init_schema(conn: sqlite3.Connection) -> None:
    """
    Create the tables if they do not exist and add columns introduced in
    later versions. Safe to call on every start.
    """
    conn.execute(SCHEMA)
    conn.execute(IMAGES_SCHEMA)
    conn.execute(VOLUMES_SCHEMA)
    conn.execute(NETWORKS_SCHEMA)
    conn.execute(HOST_USAGE_SCHEMA)
    conn.execute(UI_SETTINGS_SCHEMA)
    conn.execute(APP_STATUS_SCHEMA)
    conn.execute(EVENTS_SCHEMA)
    for statement in EVENTS_INDEXES:
        conn.execute(statement)
    conn.execute(METRICS_HISTORY_SCHEMA)
    conn.execute(METRICS_HISTORY_INDEX)
    for table, columns in ADDED_TABLE_COLUMNS.items():
        existing_columns = {row["name"] for row in conn.execute(TABLE_INFO[table])}
        for column, statement in columns.items():
            if column not in existing_columns:
                conn.execute(statement)
    existing = {row["name"] for row in conn.execute("PRAGMA table_info(containers)")}
    for column, statement in ADDED_COLUMNS.items():
        if column not in existing:
            conn.execute(statement)
    conn.commit()


def upsert_snapshot(conn: sqlite3.Connection, snapshot: ContainerSnapshot, seen_at: str) -> None:
    """Insert a new container row or update the existing one (by ID)."""
    row = snapshot.to_dict()
    row["labels"] = json.dumps(row["labels"], sort_keys=True)
    row["networks"] = json.dumps(row["networks"])
    row["mounts"] = json.dumps(row["mounts"])
    row["ports"] = json.dumps(row["ports"])
    row["health_log"] = json.dumps(row["health_log"])
    row["oom_killed"] = int(row["oom_killed"])
    row["is_compose"] = int(row["is_compose"])
    row["last_seen_at"] = seen_at
    conn.execute(UPSERT, row)


def mark_seen(conn: sqlite3.Connection, container_id: str, seen_at: str) -> None:
    """
    Refresh only `last_seen_at` for a container that exists in Docker but
    whose snapshot could not be built, so it is not treated as removed.
    """
    conn.execute(
        "UPDATE containers SET last_seen_at = ? WHERE id = ?",
        (seen_at, container_id),
    )


def delete_missing(conn: sqlite3.Connection, run_started_at: str, table: str = "containers") -> int:
    """
    Delete rows not refreshed during the current run (objects removed
    from Docker). Returns the number of deleted rows.
    """
    cursor = conn.execute(DELETE_MISSING[table], (run_started_at,))
    return cursor.rowcount


def upsert_image(conn: sqlite3.Connection, image: ImageSnapshot, seen_at: str) -> None:
    """Insert a new image row or update the existing one (by ID)."""
    row = image.to_dict()
    row["tags"] = json.dumps(row["tags"])
    row["digests"] = json.dumps(row["digests"])
    row["labels"] = json.dumps(row["labels"], sort_keys=True)
    row["last_seen_at"] = seen_at
    conn.execute(UPSERT_IMAGE, row)


def upsert_volume(conn: sqlite3.Connection, volume: VolumeSnapshot, seen_at: str) -> None:
    """
    Insert a new volume row or update the existing one (by name). The size
    columns are not touched here: see save_disk_usage().
    """
    row = volume.to_dict()
    row["labels"] = json.dumps(row["labels"], sort_keys=True)
    row["options"] = json.dumps(row["options"], sort_keys=True)
    row["anonymous"] = int(row["anonymous"])
    row["last_seen_at"] = seen_at
    conn.execute(UPSERT_VOLUME, row)


def upsert_network(conn: sqlite3.Connection, network: NetworkSnapshot, seen_at: str) -> None:
    """Insert a new network row or update the existing one (by ID)."""
    row = network.to_dict()
    for key in ("subnets", "containers"):
        row[key] = json.dumps(row[key])
    for key in ("options", "labels"):
        row[key] = json.dumps(row[key], sort_keys=True)
    for key in ("internal", "attachable", "ingress", "enable_ipv4", "enable_ipv6"):
        row[key] = int(row[key])
    row["last_seen_at"] = seen_at
    conn.execute(UPSERT_NETWORK, row)


def fetch_networks(conn: sqlite3.Connection) -> List[Dict[str, Any]]:
    """Read all network rows back with JSON fields decoded (used by tests)."""
    rows = conn.execute("SELECT * FROM networks ORDER BY name").fetchall()
    result = []
    for r in rows:
        item = dict(r)
        for key in ("subnets", "options", "labels", "containers"):
            item[key] = json.loads(item[key])
        result.append(item)
    return result


def fetch_image_details(conn: sqlite3.Connection) -> Dict[str, Tuple[Any, Any, Any, Any]]:
    """
    (architecture, os, command, working_dir) of already inspected images, so
    they are not inspected again. Rows from older versions (command NULL)
    are left out and get inspected once more.
    """
    rows = conn.execute(
        "SELECT id, architecture, os, command, working_dir FROM images "
        "WHERE architecture IS NOT NULL AND command IS NOT NULL"
    ).fetchall()
    return {r["id"]: (r["architecture"], r["os"], r["command"], r["working_dir"]) for r in rows}


def fetch_images(conn: sqlite3.Connection) -> List[Dict[str, Any]]:
    """Read all image rows back with JSON fields decoded (used by tests)."""
    rows = conn.execute("SELECT * FROM images ORDER BY id").fetchall()
    result = []
    for r in rows:
        item = dict(r)
        for key in ("tags", "digests", "labels"):
            item[key] = json.loads(item[key])
        result.append(item)
    return result


def fetch_volumes(conn: sqlite3.Connection) -> List[Dict[str, Any]]:
    """Read all volume rows back with JSON fields decoded (used by tests)."""
    rows = conn.execute("SELECT * FROM volumes ORDER BY name").fetchall()
    result = []
    for r in rows:
        item = dict(r)
        item["labels"] = json.loads(item["labels"])
        item["options"] = json.loads(item["options"])
        item["anonymous"] = bool(item["anonymous"])
        result.append(item)
    return result


def fetch_containers(conn: sqlite3.Connection) -> List[Dict[str, Any]]:
    """
    Read all container rows back as plain dicts with JSON fields decoded
    (used by tests; the dashboard has its own read-only copy of this).
    """
    rows = conn.execute("SELECT * FROM containers ORDER BY name").fetchall()
    result = []
    for r in rows:
        item = dict(r)
        item["labels"] = json.loads(item["labels"])
        item["networks"] = json.loads(item["networks"])
        item["mounts"] = json.loads(item["mounts"])
        item["ports"] = json.loads(item["ports"])
        item["health_log"] = json.loads(item["health_log"])
        item["oom_killed"] = bool(item["oom_killed"])
        item["is_compose"] = bool(item["is_compose"])
        result.append(item)
    return result


def save_disk_usage(conn: sqlite3.Connection, usage: DiskUsage, measured_at: str) -> None:
    """
    Store volume sizes and image disk usage in their own transaction.
    The size columns of volumes are written only here, so the regular
    upsert (every pass) keeps the last measured size. A volume created
    after the last measurement has NULL size until the next one.
    """
    with conn:
        for name, size in usage.volume_sizes.items():
            conn.execute(
                "UPDATE volumes SET size_bytes = ?, size_measured_at = ? WHERE name = ?",
                (size, measured_at, name),
            )
        conn.execute(
            "INSERT INTO host_usage (key, value, measured_at) VALUES ('image_layers_bytes', ?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value, measured_at = excluded.measured_at",
            (usage.image_layers_bytes, measured_at),
        )


# --- Settings page --------------------------------------------------------------


def fetch_ui_settings(conn: sqlite3.Connection) -> Dict[str, str]:
    """Values saved on the Settings page: {environment variable name: value}."""
    return {row["key"]: row["value"] for row in conn.execute("SELECT key, value FROM ui_settings")}


def save_ui_settings(conn: sqlite3.Connection, changes: Dict[str, Any], updated_at: str) -> None:
    """
    Store changed values; None removes the row ("Reset to .env"). The caller
    commits, together with the status that describes the new values.
    """
    for key, value in changes.items():
        if value is None:
            conn.execute("DELETE FROM ui_settings WHERE key = ?", (key,))
        else:
            conn.execute(
                "INSERT INTO ui_settings (key, value, updated_at) VALUES (?, ?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at",
                (key, value, updated_at),
            )


def save_app_status(conn: sqlite3.Connection, key: str, value: Any, updated_at: str) -> None:
    """Publish a JSON document for the dashboard (the caller commits)."""
    conn.execute(
        "INSERT INTO app_status (key, value, updated_at) VALUES (?, ?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at",
        (key, json.dumps(value, sort_keys=True), updated_at),
    )


# --- Docker events ------------------------------------------------------------


def insert_event(conn: sqlite3.Connection, event: ContainerEvent) -> bool:
    """Store one event and commit; False if it was already stored."""
    with conn:
        cursor = conn.execute(INSERT_EVENT, event.to_dict())
    return cursor.rowcount == 1


def last_event_time_nano(conn: sqlite3.Connection) -> Optional[int]:
    """Time of the newest stored event (where to resume the stream), None if there is none."""
    row = conn.execute("SELECT MAX(time_nano) AS last FROM events").fetchone()
    return row["last"]


def prune_events(conn: sqlite3.Connection, older_than_nano: int, max_rows: int) -> int:
    """Delete events older than the given time and all but the newest max_rows; returns the count."""
    with conn:
        removed = conn.execute("DELETE FROM events WHERE time_nano < ?", (older_than_nano,)).rowcount
        removed += conn.execute(
            """
            DELETE FROM events WHERE id IN (
                SELECT id FROM events ORDER BY time_nano DESC, id DESC LIMIT -1 OFFSET ?
            )
            """,
            (max_rows,),
        ).rowcount
    return removed


def fetch_events(conn: sqlite3.Connection) -> List[Dict[str, Any]]:
    """All events, newest first (used by tests; the dashboard has its own queries)."""
    return [dict(r) for r in conn.execute("SELECT * FROM events ORDER BY time_nano DESC, id DESC")]


# --- Metrics history ------------------------------------------------------------


def insert_history_point(conn: sqlite3.Connection, snapshot: ContainerSnapshot, time_ms: int) -> None:
    """Add one container's values of this pass to the history (the caller commits)."""
    row = {
        "id": snapshot.id,
        "time_ms": time_ms,
        "running": int(snapshot.status in RUNNING_STATES),
        "started_at": snapshot.started_at,
        "cpu_percent": snapshot.cpu_percent,
        "mem_usage_bytes": snapshot.mem_usage_bytes,
        "net_rx_bytes": snapshot.net_rx_bytes,
        "net_tx_bytes": snapshot.net_tx_bytes,
        "block_read_bytes": snapshot.block_read_bytes,
        "block_write_bytes": snapshot.block_write_bytes,
        "pids": snapshot.pids,
    }
    conn.execute(INSERT_HISTORY_POINT, row)


def prune_history(conn: sqlite3.Connection, older_than_ms: int, max_rows: int = MAX_HISTORY_ROWS) -> None:
    """
    Delete points older than the given time, points of removed containers and all but
    about the newest max_rows points (the caller commits).
    """
    conn.execute("DELETE FROM metrics_history WHERE time_ms < ?", (older_than_ms,))
    conn.execute("DELETE FROM metrics_history WHERE container_id NOT IN (SELECT id FROM containers)")
    # Whole passes are deleted: all points of a pass have the same time
    conn.execute(
        """
        DELETE FROM metrics_history WHERE time_ms <= (
            SELECT time_ms FROM metrics_history ORDER BY time_ms DESC LIMIT 1 OFFSET ?
        )
        """,
        (max_rows,),
    )


def clear_history(conn: sqlite3.Connection) -> None:
    """Delete the whole history: it was turned off (the caller commits)."""
    conn.execute("DELETE FROM metrics_history")
