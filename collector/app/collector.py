from __future__ import annotations

from typing import Dict, Any, List, Optional

from docker.models.containers import Container

from app.models import ContainerSnapshot


def _safe_get(d: Dict[str, Any], *path: str) -> Any:
    """
    Safe nested dict getter.
    Example: _safe_get(attrs, "State", "Status")
    """
    cur: Any = d
    for key in path:
        if not isinstance(cur, dict):
            return None
        cur = cur.get(key)
    return cur


def _extract_networks(attrs: Dict[str, Any]) -> List[str]:
    """
    Try to extract network names. Primary source is NetworkSettings.Networks.
    If it is empty, fallback to HostConfig.NetworkMode (common for compose).
    """
    networks = _safe_get(attrs, "NetworkSettings", "Networks")
    if isinstance(networks, dict) and networks:
        return list(networks.keys())

    # Fallback: sometimes Docker doesn't populate Networks dict (or SDK returns it empty)
    mode = _safe_get(attrs, "HostConfig", "NetworkMode")
    if isinstance(mode, str) and mode and mode != "default":
        # common values: "bridge", "host", "none", "<project>_default"
        if mode in {"bridge", "host", "none"}:
            return [mode]
        return [mode]

    return []



def _compose_info(labels: Dict[str, str]) -> tuple[bool, Optional[str], Optional[str]]:
    """
    Detect whether the container belongs to docker-compose.
    We rely on standard compose labels if present.
    """
    project = labels.get("com.docker.compose.project")
    service = labels.get("com.docker.compose.service")
    is_compose = bool(project or service)
    return is_compose, project, service


def build_container_snapshot(container: Container) -> ContainerSnapshot:
    # Ensure attrs are up-to-date (important for fields like networks)
    container.reload()
    attrs = container.attrs

    labels: Dict[str, str] = _safe_get(attrs, "Config", "Labels") or {}
    is_compose, compose_project, compose_service = _compose_info(labels)

    return ContainerSnapshot(
        id=_safe_get(attrs, "Id") or container.id,
        name=container.name,
        image=_safe_get(attrs, "Config", "Image"),
        status=_safe_get(attrs, "State", "Status"),
        created_at=_safe_get(attrs, "Created"),
        started_at=_safe_get(attrs, "State", "StartedAt"),
        labels=labels,
        networks=_extract_networks(attrs),
        is_compose=is_compose,
        compose_project=compose_project,
        compose_service=compose_service,
    )
