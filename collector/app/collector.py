"""
Container metadata and stats (CPU, memory, network and block I/O, PIDs) from the Docker API.

`build_container_snapshot()` turns one container into a ContainerSnapshot;
`collect_snapshots()` does that for all containers in parallel.
The helpers below read Docker's JSON defensively: keys can be missing
(stopped containers, older Docker versions), and missing data becomes None.
"""

from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from typing import Any, Dict, List, Optional, Tuple

from docker.errors import NotFound
from docker.models.containers import Container

from app.models import ContainerSnapshot

logger = logging.getLogger(__name__)

# Docker reports this "zero" timestamp for containers that were never started.
DOCKER_ZERO_TIME_PREFIX = "0001-01-01T00:00:00"

# Healthcheck results kept per container and the size cap of each output. Docker
# itself keeps the last 5 results with up to 4 KB of output each.
HEALTH_LOG_ENTRIES = 5
HEALTH_OUTPUT_MAX_BYTES = 1024


def _safe_get(d: Dict[str, Any], *path: str) -> Any:
    """
    Read a nested key without KeyError: None if any level is missing.
    Example: _safe_get(attrs, "State", "Status") == attrs["State"]["Status"]
    """
    cur: Any = d
    for key in path:
        if not isinstance(cur, dict):
            return None
        cur = cur.get(key)
    return cur


def _extract_networks(attrs: Dict[str, Any]) -> List[str]:
    """
    Network names. Primary source is NetworkSettings.Networks; if it is
    empty, fall back to HostConfig.NetworkMode.
    """
    networks = _safe_get(attrs, "NetworkSettings", "Networks")
    if isinstance(networks, dict) and networks:
        return list(networks.keys())

    # Fallback: the Networks map can be empty, e.g. with `container:<id>`
    # network mode (the container shares another container's network).
    # NetworkMode then holds values like "host", "none", "container:<id>".
    # "default" is skipped: it is not a real network name.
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


def _extract_mounts(attrs: Dict[str, Any]) -> List[Dict[str, Any]]:
    """
    Simplify Docker's Mounts list. For volumes the host path is an internal
    Docker directory, so only the volume name is kept; for bind mounts the
    host path (source) is the useful part.
    """
    result: List[Dict[str, Any]] = []
    for m in _safe_get(attrs, "Mounts") or []:
        if not isinstance(m, dict):
            continue
        mount_type = m.get("Type")
        result.append(
            {
                "type": mount_type,  # bind, volume, tmpfs, ...
                "name": m.get("Name") if mount_type == "volume" else None,
                "source": m.get("Source") if mount_type == "bind" else None,
                "destination": m.get("Destination"),
                "read_only": not m.get("RW", True),
            }
        )
    return result


def _extract_ports(attrs: Dict[str, Any]) -> List[Dict[str, Any]]:
    """
    Published ports from NetworkSettings.Ports, e.g.
    {"5000/tcp": [{"HostIp": "0.0.0.0", "HostPort": "5000"}], "80/tcp": None}.
    Exposed but unpublished ports (value None) are skipped.
    """
    result: List[Dict[str, Any]] = []
    ports = _safe_get(attrs, "NetworkSettings", "Ports") or {}
    for spec, bindings in sorted(ports.items()):
        if not bindings:
            continue
        container_port, _, protocol = spec.partition("/")
        for b in bindings:
            host_port = b.get("HostPort")
            result.append(
                {
                    "container_port": int(container_port) if container_port.isdigit() else container_port,
                    "protocol": protocol or "tcp",
                    "host_ip": b.get("HostIp") or "",
                    "host_port": int(host_port) if host_port and host_port.isdigit() else host_port,
                }
            )
    return result


def _compose_info(labels: Dict[str, str]) -> tuple[bool, Optional[str], Optional[str]]:
    """
    Detect whether the container belongs to docker-compose.
    We rely on standard compose labels if present.
    """
    project = labels.get("com.docker.compose.project")
    service = labels.get("com.docker.compose.service")
    is_compose = bool(project or service)
    return is_compose, project, service


def _truncate_utf8(text: str, max_bytes: int) -> tuple[str, bool]:
    """Cut text to at most max_bytes of UTF-8 without splitting a character."""
    data = text.encode("utf-8")
    if len(data) <= max_bytes:
        return text, False
    return data[:max_bytes].decode("utf-8", errors="ignore"), True


def _extract_health_log(attrs: Dict[str, Any]) -> List[Dict[str, Any]]:
    """
    Last healthcheck results from State.Health.Log, newest first.

    Docker keeps them oldest first. The output is what the healthcheck command
    printed (often an HTTP error or "connection refused"); it is stored capped,
    because it can be long and nothing but the dashboard reads it.
    """
    entries = _safe_get(attrs, "State", "Health", "Log")
    if not isinstance(entries, list):
        return []
    result = []
    for entry in reversed(entries[-HEALTH_LOG_ENTRIES:]):
        if not isinstance(entry, dict):
            continue
        output, truncated = _truncate_utf8(str(entry.get("Output") or "").strip(), HEALTH_OUTPUT_MAX_BYTES)
        exit_code = entry.get("ExitCode")
        result.append(
            {
                "start": _normalize_docker_time(entry.get("Start")),
                "end": _normalize_docker_time(entry.get("End")),
                "exit_code": exit_code if isinstance(exit_code, int) else None,
                "output": output,
                "truncated": truncated,
            }
        )
    return result


def build_container_snapshot(container: Container) -> ContainerSnapshot:
    """
    Inspect one container and, if it is running, read its CPU/memory stats.
    Raises docker.errors.NotFound if the container was removed meanwhile.
    Disk usage is added later by apply_sizes().
    """
    # Re-inspect: the container list was taken a moment ago (and may be
    # several seconds old by the time this worker runs), so get fresh attrs
    container.reload()
    attrs = container.attrs
    cpu_percent = None
    mem_usage = None
    mem_limit = None
    mem_percent = None
    io = IoStats()

    labels: Dict[str, str] = _safe_get(attrs, "Config", "Labels") or {}
    is_compose, compose_project, compose_service = _compose_info(labels)

    # stats are available only for running containers
    if container.status == "running":
        try:
            stats = _get_container_stats(container)
            cpu_percent = _calculate_cpu_percent(stats)
            mem_usage, mem_limit, mem_percent = _extract_memory(stats)
            io = _extract_io(stats)
        except Exception:
            # Stats are optional: keep the snapshot, but leave a trace in the log.
            logger.warning("Could not read stats for container %s", container.name, exc_info=True)

    return ContainerSnapshot(
        id=_safe_get(attrs, "Id") or container.id,
        name=container.name,
        image=_safe_get(attrs, "Config", "Image"),
        image_id=_safe_get(attrs, "Image"),
        status=_safe_get(attrs, "State", "Status"),
        created_at=_normalize_docker_time(_safe_get(attrs, "Created")),
        started_at=_normalize_docker_time(_safe_get(attrs, "State", "StartedAt")),
        labels=labels,
        networks=_extract_networks(attrs),
        is_compose=is_compose,
        compose_project=compose_project,
        compose_service=compose_service,
        mounts=_extract_mounts(attrs),
        cpu_percent=cpu_percent,
        mem_usage_bytes=mem_usage,
        mem_limit_bytes=mem_limit,
        mem_percent=mem_percent,
        net_rx_bytes=io.net_rx_bytes,
        net_tx_bytes=io.net_tx_bytes,
        block_read_bytes=io.block_read_bytes,
        block_write_bytes=io.block_write_bytes,
        pids=io.pids,
        pids_limit=_pids_limit(attrs),
        health=_safe_get(attrs, "State", "Health", "Status"),
        health_log=_extract_health_log(attrs),
        health_failing_streak=_safe_get(attrs, "State", "Health", "FailingStreak") or 0,
        exit_code=_safe_get(attrs, "State", "ExitCode"),
        finished_at=_normalize_docker_time(_safe_get(attrs, "State", "FinishedAt")),
        restart_count=_safe_get(attrs, "RestartCount") or 0,
        oom_killed=bool(_safe_get(attrs, "State", "OOMKilled")),
        ports=_extract_ports(attrs),
    )


def _calculate_cpu_percent(stats: Dict[str, Any]) -> Optional[float]:
    """
    CPU % calculated the same way as `docker stats`.

    The stats response holds two readings: `cpu_stats` (now) and
    `precpu_stats` (about 1 s earlier). CPU % = the container's share of
    the host CPU time between them, times the number of CPUs. So 100% means
    one full core, and a multi-threaded container can go above 100%.
    Returns None (not 0) when a reading is missing, e.g. right after start.
    """
    cpu_stats = stats.get("cpu_stats") or {}
    precpu_stats = stats.get("precpu_stats") or {}

    cpu_usage = (cpu_stats.get("cpu_usage") or {}).get("total_usage")
    precpu_usage = (precpu_stats.get("cpu_usage") or {}).get("total_usage")
    system_cpu = cpu_stats.get("system_cpu_usage")
    presystem_cpu = precpu_stats.get("system_cpu_usage")

    if cpu_usage is None or precpu_usage is None or system_cpu is None or presystem_cpu is None:
        return None

    cpu_delta = cpu_usage - precpu_usage
    system_delta = system_cpu - presystem_cpu
    if system_delta <= 0:
        return None

    online_cpus = cpu_stats.get("online_cpus")
    if not isinstance(online_cpus, int) or online_cpus <= 0:
        # Older Docker versions have no online_cpus: count the per-CPU entries
        per_cpu = (cpu_stats.get("cpu_usage") or {}).get("percpu_usage") or []
        online_cpus = len(per_cpu) if isinstance(per_cpu, list) else 1
    if online_cpus <= 0:
        return None  # CPU count unknown (cgroup v2 has no per-CPU list): unknown, not 0%

    return (cpu_delta / system_delta) * online_cpus * 100.0


def _extract_memory(stats: Dict[str, Any]) -> tuple[Optional[int], Optional[int], Optional[float]]:
    """
    Return (usage_bytes, limit_bytes, percent), or three Nones if unknown.
    Uses the raw `memory_stats.usage`, which includes page cache, so it can
    be higher than the figure `docker stats` shows. The limit is the host's
    memory when the container has no memory limit.
    """
    mem_stats = stats.get("memory_stats") or {}
    usage = mem_stats.get("usage")
    limit = mem_stats.get("limit")

    if not isinstance(usage, int) or not isinstance(limit, int) or limit <= 0:
        return None, None, None

    percent = (usage / limit) * 100.0
    return usage, limit, percent


@dataclass(frozen=True)
class IoStats:
    """Network, block I/O and process counts from one stats response (None = unknown)."""

    net_rx_bytes: Optional[int] = None
    net_tx_bytes: Optional[int] = None
    block_read_bytes: Optional[int] = None
    block_write_bytes: Optional[int] = None
    pids: Optional[int] = None


def _pids_limit(attrs: Dict[str, Any]) -> Optional[int]:
    """
    The PIDs limit set for the container (`--pids-limit`, Compose `pids_limit`),
    from inspect; None when none is set (null, 0 or -1). The limit in the stats
    response is not used: without an own limit it shows the host's, which
    would look like a container setting.
    """
    limit = _safe_get(attrs, "HostConfig", "PidsLimit")
    return limit if isinstance(limit, int) and limit > 0 else None


def _sum_or_none(values: List[Any]) -> Optional[int]:
    """Sum, or None if there is no value or one of them is unknown (a partial sum would be wrong)."""
    numbers = [v for v in values if isinstance(v, int)]
    return sum(numbers) if numbers and len(numbers) == len(values) else None


def _extract_io(stats: Dict[str, Any]) -> IoStats:
    """
    Totals since the container started, the same values `docker stats` shows
    (NET I/O, BLOCK I/O, PIDS). They are counters, not rates.

    - Network: summed over all interfaces in `networks`; missing for
      containers without their own network stack (`network_mode: host` or
      `none`), so None there, not 0.
    - Block I/O: `blkio_stats.io_service_bytes_recursive`, entries with the
      operation "read" / "write" (cgroup v1 writes "Read" / "Write"); None if
      the list is empty or missing (some storage setups report nothing).
    - PIDs: `pids_stats.current` (the limit comes from inspect, see _pids_limit).
    """
    rx = tx = None
    networks = stats.get("networks")
    if isinstance(networks, dict) and networks:
        interfaces = [n for n in networks.values() if isinstance(n, dict)]
        rx = _sum_or_none([n.get("rx_bytes") for n in interfaces])
        tx = _sum_or_none([n.get("tx_bytes") for n in interfaces])

    read = write = None
    entries = (stats.get("blkio_stats") or {}).get("io_service_bytes_recursive")
    if isinstance(entries, list) and entries:
        read = write = 0
        for entry in entries:
            if not isinstance(entry, dict) or not isinstance(entry.get("value"), int):
                continue
            op = str(entry.get("op", "")).lower()
            if op == "read":
                read += entry["value"]
            elif op == "write":
                write += entry["value"]

    pids = (stats.get("pids_stats") or {}).get("current")

    return IoStats(
        net_rx_bytes=rx,
        net_tx_bytes=tx,
        block_read_bytes=read,
        block_write_bytes=write,
        pids=pids if isinstance(pids, int) else None,
    )


def _get_container_stats(container: Container) -> Dict[str, Any]:
    """
    Fetch one stats response instead of a live stream. Docker waits for a
    second reading before answering (so `precpu_stats` is filled in for the
    CPU calculation); this is why the call takes 1-2 s per container.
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


# (size_rw_bytes, size_root_fs_bytes) per container ID
SizeMap = Dict[str, Tuple[Optional[int], Optional[int]]]


def fetch_container_sizes(client: Any) -> SizeMap:
    """
    Disk usage of all containers in ONE API call (container list with
    size=True). Docker computes it by scanning layers, so on hosts with many
    large containers it can take seconds; disable it with
    COLLECTOR_COLLECT_SIZE=false.
    Returns an empty map on error: sizes are optional.
    """
    try:
        rows = client.api.containers(all=True, size=True)
    except Exception:
        logger.warning("Could not read container sizes", exc_info=True)
        return {}
    sizes: SizeMap = {}
    for row in rows:
        rw = row.get("SizeRw")
        root_fs = row.get("SizeRootFs")
        # Docker omits SizeRw when it is 0 (e.g. read-only root filesystem).
        # If the total size is known, a missing SizeRw therefore means 0.
        if rw is None and isinstance(root_fs, int):
            rw = 0
        sizes[row.get("Id")] = (
            rw if isinstance(rw, int) else None,
            root_fs if isinstance(root_fs, int) else None,
        )
    return sizes


def apply_sizes(snapshot: ContainerSnapshot, sizes: SizeMap) -> ContainerSnapshot:
    """Return a copy of the snapshot with disk usage filled in (if known)."""
    rw, root_fs = sizes.get(snapshot.id, (None, None))
    return replace(snapshot, size_rw_bytes=rw, size_root_fs_bytes=root_fs)
