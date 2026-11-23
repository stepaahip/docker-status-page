from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Dict, Any, List, Optional

from docker.errors import NotFound
from docker.models.containers import Container

from app.models import ContainerSnapshot

logger = logging.getLogger(__name__)

# Docker reports this "zero" timestamp for containers that were never started.
DOCKER_ZERO_TIME_PREFIX = "0001-01-01T00:00:00"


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
    # Common values: "bridge", "host", "none", "<project>_default".
    mode = _safe_get(attrs, "HostConfig", "NetworkMode")
    if isinstance(mode, str) and mode and mode != "default":
        return [mode]

    return []


def _normalize_docker_time(value: Any) -> Optional[str]:
    """
    Return the timestamp string as is, or None if it is missing or Docker's
    zero value ("0001-01-01T00:00:00Z" means "never happened").
    """
    if not isinstance(value, str) or not value:
        return None
    if value.startswith(DOCKER_ZERO_TIME_PREFIX):
        return None
    return value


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
    cpu_percent = None
    mem_usage = None
    mem_limit = None
    mem_percent = None

    labels: Dict[str, str] = _safe_get(attrs, "Config", "Labels") or {}
    is_compose, compose_project, compose_service = _compose_info(labels)

    # stats are available only for running containers
    if container.status == "running":
        try:
            stats = _get_container_stats(container)
            cpu_percent = _calculate_cpu_percent(stats)
            mem_usage, mem_limit, mem_percent = _extract_memory(stats)
        except Exception:
            # Stats are optional: keep the snapshot, but leave a trace in the log.
            logger.warning(
                "Could not read stats for container %s", container.name, exc_info=True
            )

    return ContainerSnapshot(
        id=_safe_get(attrs, "Id") or container.id,
        name=container.name,
        image=_safe_get(attrs, "Config", "Image"),
        status=_safe_get(attrs, "State", "Status"),
        created_at=_normalize_docker_time(_safe_get(attrs, "Created")),
        started_at=_normalize_docker_time(_safe_get(attrs, "State", "StartedAt")),
        labels=labels,
        networks=_extract_networks(attrs),
        is_compose=is_compose,
        compose_project=compose_project,
        compose_service=compose_service,
        cpu_percent=cpu_percent,
        mem_usage_bytes=mem_usage,
        mem_limit_bytes=mem_limit,
        mem_percent=mem_percent,
    )

def _calculate_cpu_percent(stats: Dict[str, Any]) -> Optional[float]:
    """
    Calculate CPU % roughly the same way as docker CLI.
    """
    cpu_stats = stats.get("cpu_stats") or {}
    precpu_stats = stats.get("precpu_stats") or {}

    cpu_usage = (cpu_stats.get("cpu_usage") or {}).get("total_usage")
    precpu_usage = (precpu_stats.get("cpu_usage") or {}).get("total_usage")
    system_cpu = cpu_stats.get("system_cpu_usage")
    presystem_cpu = precpu_stats.get("system_cpu_usage")

    if None in (cpu_usage, precpu_usage, system_cpu, presystem_cpu):
        return None

    cpu_delta = cpu_usage - precpu_usage
    system_delta = system_cpu - presystem_cpu
    if system_delta <= 0:
        return None

    online_cpus = cpu_stats.get("online_cpus")
    if not isinstance(online_cpus, int) or online_cpus <= 0:
        # fallback for older engines
        per_cpu = (cpu_stats.get("cpu_usage") or {}).get("percpu_usage") or []
        online_cpus = len(per_cpu) if isinstance(per_cpu, list) else 1

    return (cpu_delta / system_delta) * online_cpus * 100.0


def _extract_memory(stats: Dict[str, Any]) -> tuple[Optional[int], Optional[int], Optional[float]]:
    """
    Return (usage_bytes, limit_bytes, percent).
    """
    mem_stats = stats.get("memory_stats") or {}
    usage = mem_stats.get("usage")
    limit = mem_stats.get("limit")

    if not isinstance(usage, int) or not isinstance(limit, int) or limit <= 0:
        return None, None, None

    percent = (usage / limit) * 100.0
    return usage, limit, percent


def _get_container_stats(container: Container) -> Dict[str, Any]:
    """
    Fetch a single stats snapshot (non-streaming).
    """
    return container.stats(stream=False)


@dataclass(frozen=True)
class CollectResult:
    """
    Outcome of collecting one container. Exactly one of these is true:
    - snapshot is set: success;
    - gone is True: the container was removed while we were collecting;
    - neither: an unexpected error (the container still exists).
    """
    container_id: str
    name: str
    snapshot: Optional[ContainerSnapshot] = None
    gone: bool = False


def _collect_one(container: Container) -> CollectResult:
    """Build a snapshot for one container without letting exceptions escape."""
    try:
        snapshot = build_container_snapshot(container)
    except NotFound:
        logger.info("Container %s disappeared during collection", container.name)
        return CollectResult(container.id, container.name, gone=True)
    except Exception:
        logger.exception("Could not build snapshot for container %s", container.name)
        return CollectResult(container.id, container.name)
    return CollectResult(container.id, container.name, snapshot=snapshot)


def collect_snapshots(containers: List[Container], max_workers: int) -> List[CollectResult]:
    """
    Collect snapshots for many containers in parallel.

    Most of the time is spent waiting for Docker (a one-shot stats call takes
    about 1-2 seconds per running container), so threads speed this up well.
    Results are returned in the same order as `containers`.
    """
    if not containers:
        return []
    workers = min(max_workers, len(containers))
    with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="collect") as pool:
        return list(pool.map(_collect_one, containers))
