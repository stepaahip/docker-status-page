"""
All SQLite access for the collector.

Storage model: one row per container ID holding its latest snapshot.
Every collector run writes rows with the same `last_seen_at` timestamp;
rows that were not refreshed in a run belong to removed containers.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any, Dict, List

from app.models import ContainerSnapshot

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
    ports           TEXT NOT NULL DEFAULT '[]'   -- JSON array
)
"""

# Columns added after the first release. Existing databases get them via
# ALTER TABLE on start-up (the statements are constants, not user input).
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
}

UPSERT = """
INSERT INTO containers (
    id, name, image, status, created_at, started_at,
    labels, networks, is_compose, compose_project, compose_service,
    cpu_percent, mem_usage_bytes, mem_limit_bytes, mem_percent, last_seen_at,
    mounts, size_rw_bytes, size_root_fs_bytes,
    health, exit_code, finished_at, restart_count, oom_killed, ports
) VALUES (
    :id, :name, :image, :status, :created_at, :started_at,
    :labels, :networks, :is_compose, :compose_project, :compose_service,
    :cpu_percent, :mem_usage_bytes, :mem_limit_bytes, :mem_percent, :last_seen_at,
    :mounts, :size_rw_bytes, :size_root_fs_bytes,
    :health, :exit_code, :finished_at, :restart_count, :oom_killed, :ports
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
    ports           = excluded.ports
"""


def connect(db_path: Path) -> sqlite3.Connection:
    """Open the database file, creating its parent directory if needed."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row  # access columns by name
    return conn


def init_schema(conn: sqlite3.Connection) -> None:
    """
    Create the table if it does not exist and add columns introduced in
    later versions. Safe to call on every start.
    """
    conn.execute(SCHEMA)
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


def delete_missing(conn: sqlite3.Connection, run_started_at: str) -> int:
    """
    Delete rows not refreshed during the current run (containers removed
    from Docker). Returns the number of deleted rows.
    """
    cursor = conn.execute(
        "DELETE FROM containers WHERE last_seen_at < ?",
        (run_started_at,),
    )
    return cursor.rowcount


def fetch_containers(conn: sqlite3.Connection) -> List[Dict[str, Any]]:
    """Read all rows back as plain dicts with JSON fields decoded."""
    rows = conn.execute("SELECT * FROM containers ORDER BY name").fetchall()
    result = []
    for r in rows:
        item = dict(r)
        item["labels"] = json.loads(item["labels"])
        item["networks"] = json.loads(item["networks"])
        item["mounts"] = json.loads(item["mounts"])
        item["ports"] = json.loads(item["ports"])
        item["oom_killed"] = bool(item["oom_killed"])
        item["is_compose"] = bool(item["is_compose"])
        result.append(item)
    return result
