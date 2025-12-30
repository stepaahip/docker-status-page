from __future__ import annotations
from app.docker_client import get_client
import json
from app.collector import build_container_snapshot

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
        print(json.dumps(snapshot.to_dict(), indent=2, ensure_ascii=False))

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
