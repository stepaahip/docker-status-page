"""
Collector entry point.

By default it runs forever: one collection pass every
COLLECTOR_INTERVAL_SECONDS (or sooner when the dashboard's Refresh button
asks for one), until it receives SIGTERM (e.g. `docker stop`) or SIGINT
(Ctrl+C). Next to the passes it measures disk usage every few minutes,
applies changes from the dashboard's Settings page between passes
(app/settings.py) and serves container log requests in a background thread
(app/logs.py).

Use --once for a single pass during development.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import signal
import sqlite3
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator, List, Optional

from docker import DockerClient

from app import config, db, events, logs, trigger
from app.collector import CollectResult, SizeMap, apply_sizes, collect_snapshots, fetch_container_sizes
from app.docker_client import get_client
from app.inventory import collect_images, collect_networks, collect_volumes, fetch_disk_usage
from app.models import ContainerSnapshot, ImageSnapshot, NetworkSnapshot, VolumeSnapshot
from app.settings import RuntimeSettings, SettingsManager

logger = logging.getLogger(__name__)

# How often the idle loop checks for a manual refresh request
TRIGGER_POLL_SECONDS = 1.0


@dataclass(frozen=True)
class PassStats:
    """Summary of one collection pass."""

    found: int
    saved: int
    failed: int
    removed: int
    duration_seconds: float
    images: int = 0
    volumes: int = 0
    networks: int = 0


# Formatting helpers for the DEBUG summary line ("n/a" = unknown, not 0)
def _bytes_to_mb(x: int | None) -> str:
    if x is None:
        return "n/a"
    return f"{x / 1024 / 1024:.1f} MB"


def _fmt_percent(x: float | None) -> str:
    if x is None:
        return "n/a"
    return f"{x:.2f}%"


def _summary_line(s: ContainerSnapshot) -> str:
    """One human-friendly line per container (no labels: they may contain secrets)."""
    return (
        f"{s.name} status={s.status} "
        f"cpu={_fmt_percent(s.cpu_percent)} "
        f"mem={_bytes_to_mb(s.mem_usage_bytes)} / {_bytes_to_mb(s.mem_limit_bytes)} "
        f"({_fmt_percent(s.mem_percent)}) "
        f"networks={','.join(s.networks) or 'n/a'} "
        f"compose={'yes' if s.is_compose else 'no'}"
    )


def _save_containers(
    conn: sqlite3.Connection,
    results: List[CollectResult],
    sizes: SizeMap,
    seen_at: str,
    print_json: bool,
) -> tuple[int, int, int]:
    """Write the collected containers, drop removed ones. Returns (saved, failed, removed)."""
    saved = failed = 0
    for r in results:
        if r.snapshot is not None:
            snapshot = apply_sizes(r.snapshot, sizes)
            db.upsert_snapshot(conn, snapshot, seen_at)
            saved += 1
            logger.debug(_summary_line(snapshot))
            if print_json:
                print(json.dumps(snapshot.to_dict(), indent=2, ensure_ascii=False))
        elif not r.gone:
            # Container still exists; keep its previous row instead of deleting it
            db.mark_seen(conn, r.container_id, seen_at)
            failed += 1
        # gone: nothing to do, delete_missing() drops its row
    return saved, failed, db.delete_missing(conn, seen_at)


def _save_inventory(
    conn: sqlite3.Connection,
    images: List[ImageSnapshot],
    volumes: List[VolumeSnapshot],
    networks: List[NetworkSnapshot],
    seen_at: str,
) -> None:
    """Write images, volumes and networks, drop the ones that are gone."""
    for image in images:
        db.upsert_image(conn, image, seen_at)
    db.delete_missing(conn, seen_at, "images")
    for volume in volumes:
        db.upsert_volume(conn, volume, seen_at)
    db.delete_missing(conn, seen_at, "volumes")
    for network in networks:
        db.upsert_network(conn, network, seen_at)
    db.delete_missing(conn, seen_at, "networks")


def _save_history(
    conn: sqlite3.Connection, results: List[CollectResult], seen_at: datetime, history_minutes: int
) -> None:
    """Add a point per container for the charts and drop the old ones. 0 minutes = history is off."""
    if history_minutes == 0:
        db.clear_history(conn)
        return
    time_ms = int(seen_at.timestamp() * 1000)
    for r in results:
        # No snapshot = values unknown: no point, so the chart shows a gap
        if r.snapshot is not None:
            db.insert_history_point(conn, r.snapshot, time_ms)
    db.prune_history(conn, older_than_ms=time_ms - history_minutes * 60_000)


def run_once(
    client: DockerClient,
    conn: sqlite3.Connection,
    max_workers: int,
    print_json: bool = False,
    collect_size: bool = False,
    history_minutes: int = config.DEFAULT_HISTORY_MINUTES,
) -> PassStats:
    """
    Run one collection pass: read all containers, images, volumes and networks from
    Docker and update the DB in one transaction.

    Raises if Docker cannot be listed; in that case the DB is not touched.
    """
    started = time.monotonic()

    # One timestamp for the whole pass: every container seen now gets it,
    # so rows with an older timestamp belong to removed containers.
    now = datetime.now(timezone.utc)
    run_started_at = now.isoformat()

    containers = client.containers.list(all=True)

    # Slow part (Docker API calls) runs in parallel threads, outside the
    # DB transaction. SQLite writes stay in this thread.
    results = collect_snapshots(containers, max_workers)
    sizes = fetch_container_sizes(client) if collect_size else {}

    # Images and volumes: one list call each (plus an inspect for new images);
    # networks: one inspect per network
    images = collect_images(client, db.fetch_image_details(conn))
    volumes = collect_volumes(client)
    networks = collect_networks(client)

    # `with conn` = one transaction: commit on success, rollback on error
    with conn:
        saved, failed, removed = _save_containers(conn, results, sizes, run_started_at, print_json)
        _save_inventory(conn, images, volumes, networks, run_started_at)
        # After the removed containers are deleted: their history goes with them
        _save_history(conn, results, now, history_minutes)

    return PassStats(
        found=len(containers),
        saved=saved,
        failed=failed,
        removed=removed,
        duration_seconds=time.monotonic() - started,
        images=len(images),
        volumes=len(volumes),
        networks=len(networks),
    )


def startup_message(build: dict[str, str], interval: int, max_workers: int) -> str:
    """First log line: version, commit and the main settings."""
    revision = build["revision"] or "unknown commit"
    return f"Collector {build['version']} ({revision}) started: interval={interval}s workers={max_workers}"


def _connect_docker(max_workers: int) -> DockerClient:
    """Create a client and check the connection (raises if Docker is unavailable)."""
    client = get_client(max_workers)
    version = client.version()
    logger.info(
        "Connected to Docker Engine %s (API %s)",
        version.get("Version"),
        version.get("ApiVersion"),
    )
    return client


def _safe_pass(
    client: Optional[DockerClient],
    conn: sqlite3.Connection,
    max_workers: int,
    print_json: bool,
    current: RuntimeSettings,
) -> tuple[Optional[DockerClient], bool]:
    """
    Run one pass without letting errors stop the service.
    Returns the (possibly new) client and whether the pass succeeded.
    A failed pass drops the client so the next pass reconnects.
    """
    try:
        if client is None:
            client = _connect_docker(max_workers)
        stats = run_once(client, conn, max_workers, print_json, current.collect_size, current.history_minutes)
    except Exception:
        logger.exception("Collection pass failed; will retry on the next pass")
        if client is not None:
            client.close()
        return None, False

    logger.info(
        "Pass done: found=%d saved=%d failed=%d removed=%d images=%d volumes=%d networks=%d duration=%.1fs",
        stats.found,
        stats.saved,
        stats.failed,
        stats.removed,
        stats.images,
        stats.volumes,
        stats.networks,
        stats.duration_seconds,
    )
    return client, True


def measure_disk_usage(client: DockerClient, conn: sqlite3.Connection) -> bool:
    """
    Volume sizes and real image disk usage (`docker system df`). Optional
    data: a failure is logged and does not affect the collection pass.
    """
    started = time.monotonic()
    try:
        usage = fetch_disk_usage(client)
        db.save_disk_usage(conn, usage, datetime.now(timezone.utc).isoformat())
    except Exception:
        logger.warning("Could not measure disk usage; will retry later", exc_info=True)
        return False
    logger.info(
        "Disk usage measured: volumes=%d duration=%.1fs",
        len(usage.volume_sizes),
        time.monotonic() - started,
    )
    return True


def wait_for_next_pass(
    stop: threading.Event,
    interval: float,
    trigger_dir: Path,
    poll_seconds: float = TRIGGER_POLL_SECONDS,
    settings: Optional[SettingsManager] = None,
) -> None:
    """
    Sleep until the interval ends, a stop signal arrives, or the dashboard
    requests a manual refresh (checked every `poll_seconds`). Settings page
    requests are handled meanwhile; a changed interval applies to this wait.
    """
    started = time.monotonic()
    deadline = started + interval
    while not stop.is_set():
        if settings is not None and settings.process_requests():
            deadline = started + settings.current.interval_seconds
        if trigger.is_requested(trigger_dir):
            logger.info("Manual refresh requested")
            return
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return
        # wait() returns early as soon as a stop signal arrives
        stop.wait(min(poll_seconds, remaining))


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Collect Docker container snapshots.")
    parser.add_argument(
        "--once",
        action="store_true",
        help="Run a single collection pass and exit.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Also print full snapshots as JSON (may include sensitive labels).",
    )
    return parser.parse_args()


def _run_single_pass(
    conn: sqlite3.Connection, settings: SettingsManager, max_workers: int, print_json: bool
) -> int:
    """--once: one pass, then exit. Returns the exit code."""
    collect_size = settings.current.collect_size
    client, ok = _safe_pass(None, conn, max_workers, print_json, settings.current)
    if ok and collect_size:
        measure_disk_usage(client, conn)
    return 0 if ok else 1


def _stop_on_signals() -> threading.Event:
    """
    Graceful shutdown: SIGTERM and SIGINT only set the returned flag. The
    current pass finishes (and commits) before the loop exits.
    """
    stop = threading.Event()

    def _request_stop(signum: int, _frame: object) -> None:
        logger.info("Received %s, stopping after the current pass", signal.Signals(signum).name)
        stop.set()

    signal.signal(signal.SIGTERM, _request_stop)
    signal.signal(signal.SIGINT, _request_stop)
    return stop


@contextmanager
def _background_threads(
    stop: threading.Event, settings: SettingsManager, db_path: Path, trigger_dir: Path
) -> Iterator[None]:
    """Run the logs and events threads during the `with` block; `stop` must be set when it ends."""
    # Container logs requested from the dashboard are served in their own
    # thread, so they do not wait for a collection pass to finish.
    show_secrets = config.get_inspect_show_secrets()
    if show_secrets:
        logger.warning(
            "COLLECTOR_INSPECT_SHOW_SECRETS is on: the dashboard can show secret values in inspect"
        )
    logs_thread = threading.Thread(
        target=logs.serve_forever,
        # The cap is read for every request: it can change on the Settings page
        args=(stop, trigger_dir, lambda: settings.current.logs_max_bytes, show_secrets),
        name="logs",
        daemon=True,
    )
    logs_thread.start()

    # Docker events stream into the database in their own thread
    watcher = events.EventsWatcher(db_path, lambda: settings.current.events_retention_days)
    events_thread = threading.Thread(target=watcher.run, args=(stop,), name="events", daemon=True)
    events_thread.start()

    yield

    # Not in a "finally": after an unexpected error the process must exit at once (the
    # threads are daemons) and be restarted, not wait for threads nobody told to stop
    watcher.close()  # ends the wait for the next event
    events_thread.join(timeout=10)
    logs_thread.join(timeout=10)


def _collect_until_stopped(
    stop: threading.Event,
    conn: sqlite3.Connection,
    settings: SettingsManager,
    trigger_dir: Path,
    max_workers: int,
    print_json: bool,
) -> None:
    """The main loop: a pass, then wait for the interval or a manual refresh, until `stop` is set."""
    heartbeat_file = config.get_heartbeat_file()
    client: Optional[DockerClient] = None
    next_usage_at = 0.0  # measure right after the first successful pass

    while not stop.is_set():
        # Read once per pass: the Settings page may change them between passes
        current = settings.current
        # Remember whether a manual request was already waiting when the pass
        # started. A request made during the pass stays for the next pass, so
        # the user always gets data collected after the click.
        manual = trigger.is_requested(trigger_dir)
        client, ok = _safe_pass(client, conn, max_workers, print_json, current)
        if ok and heartbeat_file is not None:
            # The current interval for the health check (it may differ from the environment)
            heartbeat_file.write_text(str(current.interval_seconds), encoding="utf-8")
        if manual:
            # Cleared even if the pass failed, so the button does not hang;
            # the dashboard then shows its stale-data warning.
            trigger.clear(trigger_dir)
        # After clearing the manual request, so the Refresh button is not delayed
        if ok and current.collect_size and time.monotonic() >= next_usage_at:
            measure_disk_usage(client, conn)
            # Also after a failure: do not retry the slow call on every pass
            next_usage_at = time.monotonic() + current.disk_usage_interval_seconds
        wait_for_next_pass(stop, current.interval_seconds, trigger_dir, settings=settings)


def main() -> int:
    args = _parse_args()
    logging.basicConfig(
        level=config.get_log_level(),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    max_workers = config.get_max_workers()
    db_path = config.get_db_path()
    trigger_dir = config.get_trigger_dir()

    conn = db.connect(db_path)
    db.init_schema(conn)
    logger.info("Using database %s", db_path)

    # Environment values with the ones saved on the Settings page on top
    settings = SettingsManager(conn, os.environ, trigger_dir)
    settings.load_saved()
    logging.getLogger().setLevel(settings.current.log_level)

    if args.once:
        exit_code = _run_single_pass(conn, settings, max_workers, args.json)
        conn.close()
        return exit_code

    stop = _stop_on_signals()
    with _background_threads(stop, settings, db_path, trigger_dir):
        logger.info(startup_message(config.get_build_info(), settings.current.interval_seconds, max_workers))
        _collect_until_stopped(stop, conn, settings, trigger_dir, max_workers, args.json)
    conn.close()
    logger.info("Collector stopped")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
