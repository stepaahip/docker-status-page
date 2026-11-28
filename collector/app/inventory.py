"""
Host-level objects: images, volumes and networks.

Images and volumes come from one cheap list call each, plus one
`docker image inspect` for every image not seen before. Networks need one
`docker network inspect` each (only it lists the containers' IP addresses);
a host has few networks, and the call is fast. Volume sizes and real image disk usage
come from the slower `docker system df` (fetch_disk_usage), which main.py
runs only every few minutes.

Which containers use an image or a volume is not stored here: the dashboard
derives it from the container rows (image_id, mounts), so the data cannot
get out of sync.
"""

from __future__ import annotations

import logging
import re
import shlex
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from docker.errors import NotFound

from app.models import DiskUsage, ImageSnapshot, NetworkSnapshot, VolumeSnapshot

logger = logging.getLogger(__name__)

# Placeholders Docker uses for untagged images (older API versions)
NONE_TAG = "<none>:<none>"
NONE_DIGEST = "<none>@<none>"

# Anonymous volumes get a random 64-character hex name
ANONYMOUS_NAME_RE = re.compile(r"^[0-9a-f]{64}$")
ANONYMOUS_LABEL = "com.docker.volume.anonymous"
COMPOSE_PROJECT_LABEL = "com.docker.compose.project"

# Driver options can hold credentials, e.g. a CIFS volume with
# o="addr=nas,username=bob,password=secret". Such values are masked.
# Matching is by substring and deliberately broad ("key" also matches
# "keyfile"): hiding a harmless value is better than showing a secret.
SECRET_WORDS = ("password", "passwd", "pass", "secret", "token", "credential", "key")
MASK = "***"

# Details that need `docker image inspect`, per image ID:
# (architecture, os, command, working_dir). They never change for an image ID.
ImageDetails = Tuple[Optional[str], Optional[str], Optional[str], Optional[str]]
KnownDetails = Dict[str, ImageDetails]


def _unix_to_iso(value: Any) -> Optional[str]:
    """Image `Created` is a Unix timestamp; store it like other times (ISO, UTC)."""
    if not isinstance(value, (int, float)) or value <= 0:
        return None
    return datetime.fromtimestamp(value, tz=timezone.utc).isoformat()


def _positive_int(value: Any) -> Optional[int]:
    """
    Return a size in bytes (0 included), or None. Docker uses -1 for
    "not calculated"; keep that as None, not as a size.
    """
    return value if isinstance(value, int) and value >= 0 else None


def _is_secret(name: str) -> bool:
    name = name.lower()
    return any(word in name for word in SECRET_WORDS)


def mask_options(options: Optional[Dict[str, Any]]) -> Dict[str, str]:
    """
    Copy driver options, hiding secret-looking values:
    - whole value when the option name looks secret ({"password": "x"});
    - single "key=value" parts inside mount options ({"o": "user=a,password=x"}).
    """
    result: Dict[str, str] = {}
    for name, value in (options or {}).items():
        value = "" if value is None else str(value)
        if _is_secret(name):
            result[name] = MASK
            continue
        parts = []
        for part in value.split(","):
            key, sep, _ = part.partition("=")
            parts.append(f"{key}={MASK}" if sep and _is_secret(key) else part)
        result[name] = ",".join(parts)
    return result


def _as_list(value: Any) -> List[str]:
    if isinstance(value, list):
        return [str(v) for v in value]
    return [str(value)] if value else []


def _inspect_details(client: Any, image_id: str) -> ImageDetails:
    """Architecture, OS, command and working dir: one inspect call per image."""
    try:
        attrs = client.api.inspect_image(image_id)
    except NotFound:
        return None, None, None, None  # removed between the list and the inspect
    config = attrs.get("Config") or {}
    command = _as_list(config.get("Entrypoint")) + _as_list(config.get("Cmd"))
    return (
        attrs.get("Architecture"),
        attrs.get("Os"),
        shlex.join(command),  # "" if the image has no command
        config.get("WorkingDir") or "",
    )


def collect_images(client: Any, known: KnownDetails) -> List[ImageSnapshot]:
    """
    All top-level images (`docker image ls`, without intermediate layers).

    `known` comes from the database. An image ID is a hash of the image
    content, so these details never change: only new images are inspected,
    not all of them on every pass.
    """
    images: List[ImageSnapshot] = []
    for row in client.api.images():
        image_id = row.get("Id")
        if not image_id:
            continue
        details = known.get(image_id) or _inspect_details(client, image_id)
        architecture, os_name, command, working_dir = details
        images.append(
            ImageSnapshot(
                id=image_id,
                tags=sorted(t for t in row.get("RepoTags") or [] if t != NONE_TAG),
                digests=sorted(d for d in row.get("RepoDigests") or [] if d != NONE_DIGEST),
                created_at=_unix_to_iso(row.get("Created")),
                size_bytes=_positive_int(row.get("Size")),
                labels=row.get("Labels") or {},
                architecture=architecture,
                os=os_name,
                command=command,
                working_dir=working_dir,
            )
        )
    return images


def collect_volumes(client: Any) -> List[VolumeSnapshot]:
    """All volumes (`docker volume ls`). The host path is not kept."""
    response = client.api.volumes() or {}
    for warning in response.get("Warnings") or []:
        logger.warning("Docker volume list warning: %s", warning)

    volumes: List[VolumeSnapshot] = []
    for row in response.get("Volumes") or []:
        name = row.get("Name")
        if not name:
            continue
        labels = row.get("Labels") or {}
        volumes.append(
            VolumeSnapshot(
                name=name,
                driver=row.get("Driver"),
                scope=row.get("Scope"),
                created_at=row.get("CreatedAt") or None,
                labels=labels,
                options=mask_options(row.get("Options")),
                anonymous=ANONYMOUS_LABEL in labels or bool(ANONYMOUS_NAME_RE.match(name)),
                compose_project=labels.get(COMPOSE_PROJECT_LABEL),
            )
        )
    return volumes


def _network_subnets(attrs: Dict[str, Any]) -> List[Dict[str, Any]]:
    """IPAM configuration plus address usage per subnet (Docker 29+: Status.IPAM)."""
    usage = ((attrs.get("Status") or {}).get("IPAM") or {}).get("Subnets") or {}
    subnets = []
    for config in (attrs.get("IPAM") or {}).get("Config") or []:
        subnet = config.get("Subnet")
        if not subnet:
            continue
        status = usage.get(subnet) or {}
        subnets.append(
            {
                "subnet": subnet,
                "gateway": config.get("Gateway") or None,
                "ip_range": config.get("IPRange") or None,  # pool for dynamic addresses, if limited
                "ips_in_use": _positive_int(status.get("IPsInUse")),
                "ips_available": _positive_int(status.get("DynamicIPsAvailable")),
            }
        )
    return subnets


def _network_endpoints(attrs: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Containers with an endpoint in the network (running ones), sorted by name."""
    endpoints = []
    for container_id, info in (attrs.get("Containers") or {}).items():
        info = info or {}
        endpoints.append(
            {
                "id": container_id,
                "name": info.get("Name") or "",
                "ipv4": info.get("IPv4Address") or None,  # with prefix, e.g. "172.18.0.2/16"
                "ipv6": info.get("IPv6Address") or None,
                "mac": info.get("MacAddress") or None,
            }
        )
    return sorted(endpoints, key=lambda e: e["name"])


def collect_networks(client: Any) -> List[NetworkSnapshot]:
    """All networks (`docker network ls`), each with `docker network inspect` details."""
    networks: List[NetworkSnapshot] = []
    for row in client.api.networks():
        network_id = row.get("Id")
        if not network_id:
            continue
        try:
            attrs = client.api.inspect_network(network_id)
        except NotFound:
            continue  # removed between the list and the inspect
        labels = attrs.get("Labels") or {}
        networks.append(
            NetworkSnapshot(
                id=network_id,
                name=attrs.get("Name") or row.get("Name") or network_id[:12],
                driver=attrs.get("Driver"),
                scope=attrs.get("Scope"),
                created_at=attrs.get("Created") or None,
                internal=bool(attrs.get("Internal")),
                attachable=bool(attrs.get("Attachable")),
                ingress=bool(attrs.get("Ingress")),
                # EnableIPv4 appeared in Docker 28; older engines always have IPv4
                enable_ipv4=bool(attrs.get("EnableIPv4", True)),
                enable_ipv6=bool(attrs.get("EnableIPv6")),
                ipam_driver=(attrs.get("IPAM") or {}).get("Driver"),
                subnets=_network_subnets(attrs),
                options=mask_options(attrs.get("Options")),
                labels=labels,
                containers=_network_endpoints(attrs),
                compose_project=labels.get(COMPOSE_PROJECT_LABEL),
            )
        )
    return networks


def fetch_disk_usage(client: Any) -> DiskUsage:
    """
    One `docker system df` call. Docker walks through every volume's files to
    size it, so this is slow on big volumes and runs only every few minutes.
    Volumes Docker cannot measure (drivers other than `local`, e.g. NFS
    plugins) report -1: kept as None.
    """
    df = client.df()
    sizes: Dict[str, Optional[int]] = {}
    for row in df.get("Volumes") or []:
        name = row.get("Name")
        if name:
            sizes[name] = _positive_int((row.get("UsageData") or {}).get("Size"))
    return DiskUsage(volume_sizes=sizes, image_layers_bytes=_positive_int(df.get("LayersSize")))
