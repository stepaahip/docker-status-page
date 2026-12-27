"""
Docker container events: a timeline of what happened (created, started, died,
killed by OOM, killed, restarted, health changes, removed).

A background thread keeps a streaming `GET /events` request open and stores
each container event in the `events` table, with its own SQLite connection.
When the stream ends (the API proxy closes a quiet connection after a few
minutes, Docker restarts, a network error), it reconnects with `since` = the
time of the last stored event, so nothing in between is lost; that event
arrives again and is ignored by the table's UNIQUE key. Docker keeps only a
short buffer of past events, so events from a longer collector downtime are
missing.

Only a few fields of each event are stored: no labels, no environment.
Old events are removed after COLLECTOR_EVENTS_RETENTION_DAYS, and never more
than MAX_EVENTS are kept.
"""

from __future__ import annotations

import logging
import re
import sqlite3
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Optional

from docker import DockerClient

from app import db
from app.docker_client import get_client
from app.models import ContainerEvent

logger = logging.getLogger(__name__)

# Container events that tell what happened to a container. Not stored:
# exec_*, attach, resize, top, copy, export, ... (noise or interactive use)
WATCHED_ACTIONS = ("create", "start", "die", "oom", "kill", "restart", "health_status", "destroy")
MAX_EVENTS = 10_000
PRUNE_EVERY_SECONDS = 3600
# Longer than the API proxy's 5 min idle timeout: normally the proxy ends a
# quiet stream first and the thread reconnects at once
STREAM_TIMEOUT_SECONDS = 360
# Pause before reconnecting after a failed connection, growing up to the last value
RECONNECT_DELAYS = (1, 2, 5, 10, 30)
CONTAINER_ID_RE = re.compile(r"^[0-9a-f]{12,64}$")
NANO = 1_000_000_000


def iso_from_nano(time_nano: int) -> str:
    """Docker's timeNano -> ISO 8601 UTC with microseconds."""
    seconds, nanos = divmod(time_nano, NANO)
    return datetime.fromtimestamp(seconds, timezone.utc).replace(microsecond=nanos // 1000).isoformat()


def since_argument(time_nano: int) -> str:
    """timeNano -> the `since` value Docker accepts: seconds with nanoseconds."""
    seconds, nanos = divmod(time_nano, NANO)
    return f"{seconds}.{nanos:09d}"


def _int_or_none(value: Any) -> Optional[int]:
    try:
        return int(value)
    except TypeError, ValueError:
        return None


def _dict_or_empty(value: Any) -> Dict[str, Any]:
    return value if isinstance(value, dict) else {}


def parse_event(raw: Any) -> Optional[ContainerEvent]:
    """
    One decoded event from the stream -> ContainerEvent, or None for events
    that are not stored (other types or actions, malformed data).
    """
    if not isinstance(raw, dict) or raw.get("Type") != "container":
        return None
    # "health_status: unhealthy" carries the new state after the colon
    action, _, detail = str(raw.get("Action") or "").partition(":")
    action = action.strip()
    if action not in WATCHED_ACTIONS:
        return None
    actor = _dict_or_empty(raw.get("Actor"))
    container_id = actor.get("ID")
    if not isinstance(container_id, str) or not CONTAINER_ID_RE.match(container_id):
        return None
    attributes = _dict_or_empty(actor.get("Attributes"))
    time_nano = _int_or_none(raw.get("timeNano"))
    if time_nano is None:
        seconds = _int_or_none(raw.get("time"))
        if seconds is None:
            return None
        time_nano = seconds * NANO
    return ContainerEvent(
        time_nano=time_nano,
        time=iso_from_nano(time_nano),
        container_id=container_id,
        container_name=attributes.get("name"),
        image=attributes.get("image"),
        compose_project=attributes.get("com.docker.compose.project"),
        action=action,
        exit_code=_int_or_none(attributes.get("exitCode")) if action == "die" else None,
        signal=str(attributes["signal"]) if action == "kill" and "signal" in attributes else None,
        health=(detail.strip() or None) if action == "health_status" else None,
    )


class EventsWatcher:
    """Streams Docker events into the database until stopped (run in a thread)."""

    def __init__(
        self,
        db_path: Path,
        retention_days: Callable[[], int],
        client_factory: Callable[[], DockerClient] = lambda: get_client(timeout=STREAM_TIMEOUT_SECONDS),
    ) -> None:
        self.db_path = db_path
        # Asked at every cleanup: it can be changed on the Settings page
        self.retention_days = retention_days
        self.client_factory = client_factory
        self._stream: Any = None
        self._lock = threading.Lock()
        self._next_prune = 0.0

    def close(self) -> None:
        """Stop waiting for events (called from the main thread on shutdown)."""
        with self._lock:
            stream = self._stream
        if stream is not None:
            try:
                stream.close()
            except Exception:  # noqa: S110 - closing a broken stream on shutdown; nothing to report
                pass

    def prune(self, conn: sqlite3.Connection, now: Optional[float] = None) -> int:
        """Remove events past the retention time and above MAX_EVENTS."""
        now = time.time() if now is None else now
        cutoff = int((now - self.retention_days() * 86400) * NANO)
        removed = db.prune_events(conn, cutoff, MAX_EVENTS)
        if removed:
            logger.info("Removed %d old Docker events", removed)
        return removed

    def _prune_if_due(self, conn: sqlite3.Connection) -> None:
        if time.monotonic() >= self._next_prune:
            self._next_prune = time.monotonic() + PRUNE_EVERY_SECONDS
            self.prune(conn)

    def watch_once(self, conn: sqlite3.Connection, stop: threading.Event) -> int:
        """
        Open the stream and store events until it ends. Returns the number of new
        events. Raises if the connection cannot be opened; an error after that is
        logged here, because the stream is simply resumed.
        """
        last = db.last_event_time_nano(conn)
        if last is None:
            # First start: what Docker still has from the retention period
            last = int((time.time() - self.retention_days() * 86400) * NANO)
        client = self.client_factory()
        try:
            stream = client.events(
                since=since_argument(last),
                filters={"type": ["container"], "event": list(WATCHED_ACTIONS)},
                decode=True,
            )
            with self._lock:
                self._stream = stream
            logger.debug("Watching Docker events since %s", iso_from_nano(last))
            stored = 0
            try:
                for raw in stream:
                    if stop.is_set():
                        break
                    event = parse_event(raw)
                    if event is not None and db.insert_event(conn, event):
                        stored += 1
                        logger.debug("Event: %s %s", event.action, event.container_name)
                    self._prune_if_due(conn)
            except sqlite3.Error:
                logger.warning("Could not store a Docker event; resuming the stream", exc_info=True)
            except Exception as exc:
                # Usually a quiet stream closed by the proxy or the read timeout
                logger.debug("Docker events stream ended: %s", exc)
            return stored
        finally:
            with self._lock:
                self._stream = None
            client.close()

    def run(self, stop: threading.Event) -> None:
        """Thread body: watch, reconnect, clean up, until `stop` is set."""
        conn = db.connect(self.db_path)
        failures = 0
        try:
            while not stop.is_set():
                try:
                    self._prune_if_due(conn)
                    self.watch_once(conn, stop)
                    failures = 0
                    stop.wait(0.5)  # avoid a tight loop if the stream ends at once
                except Exception:
                    if stop.is_set():
                        break
                    delay = RECONNECT_DELAYS[min(failures, len(RECONNECT_DELAYS) - 1)]
                    # Full details once, then a short line while Docker stays unavailable
                    logger.warning(
                        "Cannot read Docker events; retrying in %ds", delay, exc_info=failures == 0
                    )
                    failures += 1
                    stop.wait(delay)
        finally:
            conn.close()
