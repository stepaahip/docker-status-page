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
    # URI form is required for mode=ro; as_uri() escapes special characters
    conn = sqlite3.connect(f"{db_path.resolve().as_uri()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def fetch_containers(db_path: Path) -> Optional[List[Dict[str, Any]]]:
    """
    Return all container rows with JSON fields decoded, or None if there is
    no data yet (the collector has not created the database or table).
    """
    if not db_path.exists():
        return None

    conn = _connect_read_only(db_path)
    try:
        rows = conn.execute(
            """
            SELECT id, name, image, status, created_at, started_at,
                   networks, is_compose, compose_project, compose_service,
                   cpu_percent, mem_usage_bytes, mem_limit_bytes, mem_percent,
                   last_seen_at
            FROM containers
            ORDER BY name
            """
        ).fetchall()
    except sqlite3.OperationalError:
        # "no such table": the file exists but the schema is not created yet
        return None
    finally:
        conn.close()

    # Labels are deliberately not selected: they may contain secrets.
    result = []
    for r in rows:
        item = dict(r)
        item["networks"] = json.loads(item["networks"])
        item["is_compose"] = bool(item["is_compose"])
        result.append(item)
    return result
