from __future__ import annotations

import argparse
import json
import logging
from datetime import datetime, timezone

from docker.errors import NotFound

from app import db
from app.collector import build_container_snapshot
from app.config import get_db_path
from app.docker_client import get_client

logger = logging.getLogger(__name__)


def _bytes_to_mb(x: int | None) -> str:
    if x is None:
        return "n/a"
    return f"{x / 1024 / 1024:.1f} MB"


def _fmt_percent(x: float | None) -> str:
    if x is None:
        return "n/a"
    return f"{x:.2f}%"


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Collect Docker container snapshots.")
    parser.add_argument(
        "--json",
        action="store_true",
        help="Also print full snapshots as JSON (may include sensitive labels).",
    )
    return parser.parse_args()


def main() -> int:
    args = _parse_args()
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    db_path = get_db_path()
    conn = db.connect(db_path)
    db.init_schema(conn)

    client = get_client()

    # Simple connectivity check
    version = client.version()
    print(f"Docker Engine: {version.get('Version')} (API: {version.get('ApiVersion')})")

    # One timestamp for the whole run: every container seen now gets it,
    # so rows with an older timestamp belong to removed containers.
    run_started_at = datetime.now(timezone.utc).isoformat()

    # If listing fails, the exception stops the run before anything is deleted.
    containers = client.containers.list(all=True)
    print(f"Found {len(containers)} containers:\n")

    saved = 0
    # `with conn` = one transaction: commit on success, rollback on error
    with conn:
        for c in containers:
            print(f"- {c.name:30} status={c.status:10} id={c.short_id}")

            try:
                snapshot = build_container_snapshot(c)
            except NotFound:
                # Removed between list() and reload(): let delete_missing() drop it
                logger.info("Container %s disappeared during collection", c.name)
                continue
            except Exception:
                # Container still exists; keep its previous row instead of deleting it
                logger.exception("Could not build snapshot for container %s", c.name)
                db.mark_seen(conn, c.id, run_started_at)
                continue

            db.upsert_snapshot(conn, snapshot, run_started_at)
            saved += 1

            # Human-friendly summary line (no labels: they may contain secrets)
            print(
                "  "
                f"cpu={_fmt_percent(snapshot.cpu_percent)} "
                f"mem={_bytes_to_mb(snapshot.mem_usage_bytes)} / {_bytes_to_mb(snapshot.mem_limit_bytes)} "
                f"({_fmt_percent(snapshot.mem_percent)}) "
                f"networks={','.join(snapshot.networks) or 'n/a'} "
                f"compose={'yes' if snapshot.is_compose else 'no'}"
            )

            # Full debug JSON only on explicit request
            if args.json:
                print(json.dumps(snapshot.to_dict(), indent=2, ensure_ascii=False))

        removed = db.delete_missing(conn, run_started_at)

    conn.close()
    print(f"\nSaved {saved} containers to {db_path}, removed {removed} stale rows.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
