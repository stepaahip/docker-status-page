from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional


@dataclass(frozen=True)
class ContainerSnapshot:
    """
    Latest known state of one container. Optional fields are None when the
    value is unknown (e.g. CPU of a stopped container), never 0.
    """

    id: str
    name: str
    image: Optional[str]  # image name from the container config, e.g. "nginx:1.27"
    status: Optional[str]  # e.g. running, exited, paused, restarting, created, dead
    created_at: Optional[str]  # ISO 8601 as returned by Docker
    started_at: Optional[str]  # None if the container was never started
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
    # Container state details from `docker inspect`
    health: Optional[str] = None  # healthy / unhealthy / starting; None = no healthcheck
    exit_code: Optional[int] = None  # last exit code (meaningful for stopped containers)
    finished_at: Optional[str] = None  # when the container last stopped
    restart_count: int = 0  # restarts done by the restart policy
    oom_killed: bool = False  # last stop was caused by the OOM killer
    # Published ports: [{"container_port", "protocol", "host_ip", "host_port"}]
    ports: List[Dict[str, Any]] = field(default_factory=list)
    # Image ID ("sha256:..."); unlike the name it still matches after a re-tag
    image_id: Optional[str] = None
    # Last healthcheck results, newest first: [{"start", "end", "exit_code", "output",
    # "truncated"}]. Output is capped (HEALTH_OUTPUT_MAX_BYTES in collector.py).
    health_log: List[Dict[str, Any]] = field(default_factory=list)
    health_failing_streak: int = 0  # failed checks in a row (0 = last one passed)
    # Totals since the container started, as `docker stats` shows them (counters,
    # not rates); None = stopped, no own network stack, or not reported
    net_rx_bytes: Optional[int] = None
    net_tx_bytes: Optional[int] = None
    block_read_bytes: Optional[int] = None
    block_write_bytes: Optional[int] = None
    pids: Optional[int] = None  # processes and threads in the container
    pids_limit: Optional[int] = None  # None = no limit set

    def to_dict(self) -> Dict[str, Any]:
        """Convert to a plain dict (for --json output and db.upsert_snapshot)."""
        return asdict(self)


@dataclass(frozen=True)
class ImageSnapshot:
    """One image on the host (from the image list)."""

    id: str  # "sha256:..."
    tags: List[str]  # empty = dangling (untagged) image
    digests: List[str]  # e.g. "nginx@sha256:..." for pulled images
    created_at: Optional[str]  # ISO 8601 UTC
    size_bytes: Optional[int]
    labels: Dict[str, str]
    architecture: Optional[str] = None  # from `docker image inspect`, e.g. amd64
    os: Optional[str] = None
    # Default command (ENTRYPOINT + CMD) and WORKDIR, also from inspect. They help
    # to recognise a dangling image: an old build has the same command as the
    # current tagged one. "" = image has none; None = not inspected.
    command: Optional[str] = None
    working_dir: Optional[str] = None

    @property
    def dangling(self) -> bool:
        return not self.tags

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class VolumeSnapshot:
    """
    One volume on the host. Its host path (Mountpoint) is deliberately not
    stored: it is an internal Docker directory (owner decision).
    """

    name: str
    driver: Optional[str]
    scope: Optional[str]
    created_at: Optional[str]
    labels: Dict[str, str]
    options: Dict[str, str]  # driver options; secret-looking values are masked
    anonymous: bool  # created by Docker without a name (hash name)
    compose_project: Optional[str]

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class NetworkSnapshot:
    """
    One network on the host, from `docker network inspect`. Only running
    containers have an endpoint (IP address) in a network; stopped containers
    are linked to their networks through the container rows.
    """

    id: str
    name: str
    driver: Optional[str]  # bridge, host, null, overlay, macvlan, ...
    scope: Optional[str]  # local / swarm
    created_at: Optional[str]
    internal: bool  # no outside access (no gateway to the host network)
    attachable: bool
    ingress: bool
    enable_ipv4: bool
    enable_ipv6: bool
    ipam_driver: Optional[str]
    # [{"subnet", "gateway", "ip_range", "ips_in_use", "ips_available"}];
    # the last two come from Docker 29+ (Status.IPAM), None on older engines
    subnets: List[Dict[str, Any]]
    options: Dict[str, str]  # driver options; secret-looking values are masked
    labels: Dict[str, str]
    # Endpoints of running containers: [{"id", "name", "ipv4", "ipv6", "mac"}]
    containers: List[Dict[str, Any]]
    compose_project: Optional[str]

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class DiskUsage:
    """Result of `docker system df` (only the parts the dashboard shows)."""

    volume_sizes: Dict[str, Optional[int]]  # volume name -> bytes (None = unknown)
    image_layers_bytes: Optional[int]  # real disk usage of all images, shared layers counted once


@dataclass(frozen=True)
class ContainerEvent:
    """One Docker container event (from GET /events), as stored in the events table."""

    time_nano: int  # Docker's timeNano: unique enough to sort and to resume the stream
    time: str  # ISO 8601 UTC
    container_id: str
    container_name: Optional[str]  # stored with the event: the container may be gone later
    image: Optional[str]
    compose_project: Optional[str]
    action: str  # create, start, die, oom, kill, restart, health_status, destroy
    exit_code: Optional[int] = None  # die
    signal: Optional[str] = None  # kill: signal number or name as Docker sends it
    health: Optional[str] = None  # health_status: healthy / unhealthy / starting

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)
