from __future__ import annotations

from dataclasses import dataclass, asdict, field
from typing import Any, Dict, List, Optional


@dataclass(frozen=True)
class ContainerSnapshot:
    id: str
    name: str
    image: Optional[str]
    status: Optional[str]
    created_at: Optional[str]
    started_at: Optional[str]
    labels: Dict[str, str]
    networks: List[str]
    cpu_percent: Optional[float]
    mem_usage_bytes: Optional[int]
    mem_limit_bytes: Optional[int]
    mem_percent: Optional[float]
    # Docker Compose metadata (derived from standard compose labels)
    is_compose: bool
    compose_project: Optional[str]
    compose_service: Optional[str]
    # Mounts: [{"type", "name", "source", "destination", "read_only"}]
    mounts: List[Dict[str, Any]] = field(default_factory=list)
    # Disk usage from Docker (None = not collected or unavailable):
    # size_rw_bytes      - files written by the container (its writable layer)
    # size_root_fs_bytes - total size of the container filesystem, including
    #                      image layers that may be shared with other containers
    size_rw_bytes: Optional[int] = None
    size_root_fs_bytes: Optional[int] = None

    def to_dict(self) -> Dict[str, Any]:
        """Convert to a plain dict (useful for JSON / DB)."""
        return asdict(self)
