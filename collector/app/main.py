from __future__ import annotations

import argparse
import json
import logging

from app.collector import build_container_snapshot
from app.docker_client import get_client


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

    client = get_client()

    # Simple connectivity check
    version = client.version()
    print(f"Docker Engine: {version.get('Version')} (API: {version.get('ApiVersion')})")

    containers = client.containers.list(all=True)
    print(f"Found {len(containers)} containers:\n")

    for c in containers:
        print(f"- {c.name:30} status={c.status:10} id={c.short_id}")

        snapshot = build_container_snapshot(c)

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

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
