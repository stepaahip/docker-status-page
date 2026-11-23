"""
Helpers shared by all pages: loading data, page header context, and small
pure functions for filtering and grouping (easy to unit test).

The data set is small (one host), so filtering is done in Python on the
full container list instead of separate SQL queries.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from app import config, trigger
from app.db import fetch_containers
from app.templating import parse_time

Container = Dict[str, Any]


def load_containers() -> Optional[List[Container]]:
    return fetch_containers(config.get_db_path())


def page_context(containers: Optional[List[Container]]) -> Dict[str, Any]:
    """Values used by base.html on every page (summary, stale warning, refresh button)."""
    last_update = None
    is_stale = True
    if containers:
        # All rows of one collector pass share last_seen_at; the newest one
        # is the time of the last successful pass.
        last_update = max(c["last_seen_at"] for c in containers)
        moment = parse_time(last_update)
        if moment is not None:
            age = (datetime.now(timezone.utc) - moment).total_seconds()
            is_stale = age > config.get_stale_after_seconds()

    return {
        "no_data": containers is None,
        "total": len(containers or []),
        "running": sum(1 for c in containers or [] if c["status"] == "running"),
        "last_update": last_update,
        "is_stale": is_stale,
        "refresh_seconds": config.get_refresh_seconds(),
        "refresh_pending": trigger.is_pending(config.get_trigger_dir()),
    }


def parse_label_filter(raw: Optional[str]) -> Optional[Tuple[str, Optional[str]]]:
    """
    "key" -> ("key", None)          match containers that have the label
    "key=value" -> ("key", "value") match an exact value
    Empty -> None (no filter).
    """
    if raw is None or raw.strip() == "":
        return None
    key, sep, value = raw.partition("=")
    return key.strip(), (value if sep else None)


def filter_by_label(
    containers: List[Container], label: Tuple[str, Optional[str]]
) -> List[Container]:
    key, value = label
    return [
        c for c in containers
        if key in c["labels"] and (value is None or c["labels"][key] == value)
    ]


def group_networks(containers: List[Container]) -> List[Dict[str, Any]]:
    """[{"name", "total", "running"}] sorted by network name."""
    total: Counter = Counter()
    running: Counter = Counter()
    for c in containers:
        for net in c["networks"]:
            total[net] += 1
            if c["status"] == "running":
                running[net] += 1
    return [{"name": n, "total": total[n], "running": running[n]} for n in sorted(total)]


def group_labels(containers: List[Container]) -> List[Dict[str, Any]]:
    """[{"key", "total", "values": [(value, count), ...]}] sorted by key."""
    values: Dict[str, Counter] = defaultdict(Counter)
    for c in containers:
        for key, value in c["labels"].items():
            values[key][value] += 1
    return [
        {
            "key": key,
            "total": sum(counter.values()),
            "values": sorted(counter.items()),
        }
        for key, counter in sorted(values.items())
    ]
