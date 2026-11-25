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
from app.state import attention_reasons
from app.templating import parse_time

Container = Dict[str, Any]


def load_containers() -> Optional[List[Container]]:
    """All container rows, or None if the collector has not written any data yet."""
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


def filter_by_label(containers: List[Container], label: Tuple[str, Optional[str]]) -> List[Container]:
    key, value = label
    return [c for c in containers if key in c["labels"] and (value is None or c["labels"][key] == value)]


def words_match(text: str, query: str) -> bool:
    """True if every word of the query occurs in the text (case-insensitive)."""
    text = text.lower()
    return all(word in text for word in query.lower().split())


def group_networks(containers: List[Container]) -> List[Dict[str, Any]]:
    """[{"name", "total", "running", "containers": [names]}] sorted by network name."""
    members: Dict[str, List[str]] = defaultdict(list)
    running: Counter = Counter()
    for c in containers:
        for net in c["networks"]:
            members[net].append(c["name"])
            if c["status"] == "running":
                running[net] += 1
    return [
        {
            "name": n,
            "total": len(members[n]),
            "running": running[n],
            "containers": sorted(members[n]),
        }
        for n in sorted(members)
    ]


def search_networks(networks: List[Dict[str, Any]], query: str) -> List[Dict[str, Any]]:
    """Keep networks whose name or attached container names match the query."""
    return [n for n in networks if words_match("\n".join([n["name"], *n["containers"]]), query)]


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


def search_labels(labels: List[Dict[str, Any]], query: str) -> List[Dict[str, Any]]:
    """
    Keep labels matching the query. Each value is checked as "key=value",
    so a query can match the key, the value or both ("env=prod").
    Only matching values are kept; counts are recalculated for them.
    """
    result = []
    for label in labels:
        values = [
            (value, count)
            for value, count in label["values"]
            if words_match(f"{label['key']}={value}", query)
        ]
        if values:
            result.append(
                {
                    "key": label["key"],
                    "total": sum(count for _, count in values),
                    "values": values,
                }
            )
    return result


# --- Search, quick filters and sorting for the container table -------------

STATE_FILTERS = ("all", "running", "stopped", "problems")
SORT_KEYS = ("name", "status", "cpu", "memory", "disk", "started")


def _search_text(c: Container) -> str:
    """Everything a user may search for, in one lower-case string."""
    parts = [
        c["name"],
        c.get("image") or "",
        c["id"],
        c.get("status") or "",
        c.get("health") or "",
        c.get("compose_project") or "",
        c.get("compose_service") or "",
        *c["networks"],
    ]
    for key, value in c["labels"].items():
        parts += [key, value, f"{key}={value}"]
    for p in c.get("ports", []):
        parts += [str(p["host_port"]), f"{p['container_port']}/{p['protocol']}"]
    for m in c.get("mounts", []):
        parts += [m.get("name") or "", m.get("source") or "", m.get("destination") or ""]
    return "\n".join(parts).lower()


def matches_query(c: Container, query: str) -> bool:
    """
    Case-insensitive search. Several words = all must match somewhere
    (name, image, ID, status, health, compose project/service, networks,
    labels, ports, mounts). Example: "nginx prod" finds nginx containers with "prod"
    in any field.
    """
    return words_match(_search_text(c), query)


def filter_by_state(containers: List[Container], state: str) -> List[Container]:
    """Quick filter. "stopped" means every status except running (exited, paused, created, ...)."""
    if state == "running":
        return [c for c in containers if c["status"] == "running"]
    if state == "stopped":
        return [c for c in containers if c["status"] != "running"]
    if state == "problems":
        return [c for c in containers if attention_reasons(c)]
    return containers


def state_counts(containers: List[Container]) -> Dict[str, int]:
    return {s: len(filter_by_state(containers, s)) for s in STATE_FILTERS}


def _sort_value(c: Container, key: str) -> Any:
    if key == "name":
        return c["name"].lower()
    if key == "status":
        return (c.get("status") or "", c.get("health") or "")
    if key == "cpu":
        return c.get("cpu_percent")
    if key == "memory":
        return c.get("mem_usage_bytes")
    if key == "disk":
        return c.get("size_rw_bytes")
    if key == "started":
        return c.get("started_at") or None  # Docker's UTC ISO strings sort chronologically as text
    raise ValueError(key)


def sort_containers(containers: List[Container], key: str, descending: bool) -> List[Container]:
    """Sort by a column; unknown values (None, e.g. CPU of a stopped container) always go last."""
    known = [c for c in containers if _sort_value(c, key) is not None]
    unknown = [c for c in containers if _sort_value(c, key) is None]
    known.sort(key=lambda c: _sort_value(c, key), reverse=descending)
    return known + unknown
