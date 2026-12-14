"""
Container health check: `python -m app.healthcheck`.

Healthy = the heartbeat file was touched recently, i.e. the collector
finished a successful pass within the last few intervals. If Docker is
unreachable, passes fail, the heartbeat gets old and the container turns
"unhealthy" in `docker compose ps`.

The collector writes its current interval into the file: it can be changed on
the Settings page, so the environment variable alone may be out of date.
"""

from __future__ import annotations

import sys
import time

from app import config

# Allow a few missed passes (slow stats, short Docker hiccups)
MISSED_PASSES_ALLOWED = 3
# Lower bound for very short intervals: a single pass itself can take
# several seconds, so "3 x 5 s" would be too strict
MIN_MAX_AGE_SECONDS = 60


def main() -> int:
    heartbeat = config.get_heartbeat_file()
    if heartbeat is None:
        print("COLLECTOR_HEARTBEAT_FILE is not set")
        return 1

    try:
        age = time.time() - heartbeat.stat().st_mtime
        written = heartbeat.read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        print("No successful pass yet")
        return 1
    # The interval written by the collector; the environment value for an old or empty file
    interval = int(written) if written.isdigit() and int(written) > 0 else config.get_interval_seconds()
    max_age = max(MIN_MAX_AGE_SECONDS, interval * MISSED_PASSES_ALLOWED)

    if age > max_age:
        print(f"Last successful pass {age:.0f}s ago (limit {max_age}s)")
        return 1
    print(f"OK: last successful pass {age:.0f}s ago")
    return 0


if __name__ == "__main__":
    sys.exit(main())
