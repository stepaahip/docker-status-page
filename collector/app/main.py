from __future__ import annotations
from app.docker_client import get_client
import json
from app.collector import build_container_snapshot

def _bytes_to_mb(x: int | None) -> str:
    if x is None:
        return "n/a"
    return f"{x / 1024 / 1024:.1f} MB"


def _fmt_percent(x: float | None) -> str:
    if x is None:
        return "n/a"
    return f"{x:.2f}%"

def main() -> int:
    client = get_client()

    # Simple connectivity check
    version = client.version()
    print(f"Docker Engine: {version.get('Version')} (API: {version.get('ApiVersion')})")

    containers = client.containers.list(all=True)
    print(f"Found {len(containers)} containers:\n")

    for c in containers:
        print(f"- {c.name:30} status={c.status:10} id={c.short_id}")
        
        snapshot = build_container_snapshot(c)
        
        # 1) Human-friendly summary line (корисно для очей)
        print(
            "  "
            f"cpu={_fmt_percent(snapshot.cpu_percent)} "
            f"mem={_bytes_to_mb(snapshot.mem_usage_bytes)} / {_bytes_to_mb(snapshot.mem_limit_bytes)} "
            f"({_fmt_percent(snapshot.mem_percent)}) "
            f"networks={','.join(snapshot.networks) or 'n/a'} "
            f"compose={'yes' if snapshot.is_compose else 'no'}"
        )

        # 2) Debug JSON (корисно для розробки)
        print(json.dumps(snapshot.to_dict(), indent=2, ensure_ascii=False))

    return 0


if __name__ == "__main__":
    raise SystemExit(main())

