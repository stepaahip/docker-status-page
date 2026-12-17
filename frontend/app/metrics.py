"""
Prometheus metrics in the text exposition format, built from the latest
snapshot in SQLite. No client library is needed: the format is plain text.
https://prometheus.io/docs/instrumenting/exposition_formats/

Rules followed here:
- unknown values (e.g. CPU of a stopped container) are omitted, never 0;
- per-container series have only small labels (name, 12-character id) to
  keep cardinality (the number of distinct series) low; the image and
  Compose names of a container go to one `container_info` metric instead;
- Docker labels are NOT exported (they may contain secrets);
- images and volumes are exported as totals (count and size per group);
  only volumes also get one size series each (few, stable names), so a
  growing volume can be alerted on. Images have none: tags change often;
- Compose projects get container counts per project name.
"""

from __future__ import annotations

import time
from collections import Counter
from typing import Any, Dict, List, Optional, Tuple

from app import config
from app.events import ACTIONS as EVENT_ACTIONS
from app.state import attention_reasons
from app.templating import parse_time

PREFIX = "docker_status_"
HEALTH_STATES = ("healthy", "unhealthy", "starting")

Labels = Dict[str, str]


def _escape(value: str) -> str:
    """Escape a label value as the format requires: backslash, double quote and newline."""
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def _format_value(value: float) -> str:
    # bool first: True is also an int, and str(True) would print "True", not "1"
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, int):
        return str(value)
    return repr(float(value))


class MetricFamily:
    """One metric name with its HELP/TYPE lines and samples."""

    def __init__(self, name: str, help_text: str, metric_type: str = "gauge") -> None:
        self.name = PREFIX + name
        self.help_text = help_text
        self.metric_type = metric_type
        self.samples: List[Tuple[Labels, float]] = []

    def add(self, labels: Labels, value: Optional[float]) -> None:
        if value is not None:  # unknown -> no sample
            self.samples.append((labels, value))

    def render(self) -> List[str]:
        lines = [f"# HELP {self.name} {self.help_text}", f"# TYPE {self.name} {self.metric_type}"]
        for labels, value in self.samples:
            if labels:
                label_text = ",".join(f'{k}="{_escape(str(v))}"' for k, v in labels.items())
                lines.append(f"{self.name}{{{label_text}}} {_format_value(value)}")
            else:
                lines.append(f"{self.name} {_format_value(value)}")
        return lines


def _timestamp(value: Optional[str]) -> Optional[float]:
    """ISO time string -> Unix seconds; None if missing or unparsable."""
    moment = parse_time(value)
    return moment.timestamp() if moment else None


def _size_sum(items: List[Dict[str, Any]], key: str = "size_bytes") -> Optional[int]:
    """Sum of known sizes; None (no sample) if none is known."""
    sizes = [i[key] for i in items if i.get(key) is not None]
    return sum(sizes) if sizes else None


def _inventory_families(
    images: Optional[List[Dict[str, Any]]],
    volumes: Optional[List[Dict[str, Any]]],
    host_usage: Dict[str, Dict[str, Any]],
) -> List[MetricFamily]:
    """
    Images and volumes. Expects the dashboard's joined data (with
    `containers` per item, see app/inventory.py). None = no data yet: the
    families are rendered without samples.
    """
    f = {
        "images": MetricFamily("images", "Number of images (docker image ls)."),
        "images_size": MetricFamily(
            "images_size_bytes",
            "Sum of image sizes; a layer shared by several images is counted for each of them.",
        ),
        "images_disk": MetricFamily(
            "images_disk_usage_bytes",
            "Real disk usage of all images, shared layers counted once (docker system df).",
        ),
        "images_unused": MetricFamily(
            "images_unused", "Images no container (running or stopped) was created from."
        ),
        "images_unused_size": MetricFamily("images_unused_size_bytes", "Sum of sizes of unused images."),
        "images_dangling": MetricFamily(
            "images_dangling", "Untagged (dangling) images, used by a container or not."
        ),
        "images_dangling_size": MetricFamily(
            "images_dangling_size_bytes", "Sum of sizes of untagged images."
        ),
        "volumes": MetricFamily("volumes", "Number of volumes."),
        "volumes_unused": MetricFamily("volumes_unused", "Volumes no container (running or stopped) mounts."),
        "volumes_anonymous": MetricFamily(
            "volumes_anonymous", "Volumes with a random name created by Docker."
        ),
        "volumes_size": MetricFamily(
            "volumes_size_bytes", "Sum of measured volume sizes (docker system df)."
        ),
        "volumes_unused_size": MetricFamily(
            "volumes_unused_size_bytes", "Sum of measured sizes of unused volumes."
        ),
        "volume_size": MetricFamily("volume_size_bytes", "Measured size of one volume (docker system df)."),
        "measured": MetricFamily(
            "disk_usage_measured_timestamp_seconds", "Unix time of the last docker system df measurement."
        ),
    }

    if images is not None:
        unused = [i for i in images if not i["containers"]]
        dangling = [i for i in images if i["dangling"]]
        f["images"].add({}, len(images))
        f["images_size"].add({}, _size_sum(images))
        f["images_unused"].add({}, len(unused))
        f["images_unused_size"].add({}, _size_sum(unused))
        f["images_dangling"].add({}, len(dangling))
        f["images_dangling_size"].add({}, _size_sum(dangling))

    layers = host_usage.get("image_layers_bytes")
    if layers:
        f["images_disk"].add({}, layers["value"])
        f["measured"].add({}, _timestamp(layers["measured_at"]))

    if volumes is not None:
        unused_volumes = [v for v in volumes if not v["containers"]]
        f["volumes"].add({}, len(volumes))
        f["volumes_unused"].add({}, len(unused_volumes))
        f["volumes_anonymous"].add({}, sum(1 for v in volumes if v["anonymous"]))
        f["volumes_size"].add({}, _size_sum(volumes))
        f["volumes_unused_size"].add({}, _size_sum(unused_volumes))
        for v in sorted(volumes, key=lambda v: v["name"]):
            f["volume_size"].add({"name": v["name"]}, v.get("size_bytes"))

    return list(f.values())


def _network_families(networks: Optional[List[Dict[str, Any]]]) -> List[MetricFamily]:
    """Networks (see app/networks.py): totals only, like images."""
    total = MetricFamily("networks", "Number of Docker networks (docker network ls).")
    unused = MetricFamily(
        "networks_unused",
        "Networks no container (running or stopped) is connected to, built-in ones included.",
    )
    if networks is not None:
        real = [n for n in networks if n["id"]]  # without names like container:<id>
        total.add({}, len(real))
        unused.add({}, sum(1 for n in real if not n["members"]))
    return [total, unused]


def _compose_families(projects: Optional[List[Dict[str, Any]]]) -> List[MetricFamily]:
    """Compose projects (see app/compose.py): totals and per-project container counts."""
    total = MetricFamily("compose_projects", "Number of Docker Compose projects found by their labels.")
    containers = MetricFamily("compose_project_containers", "Containers of a Compose project.")
    running = MetricFamily("compose_project_containers_running", "Running containers of a Compose project.")
    if projects is not None:
        total.add({}, len(projects))
        for p in projects:
            containers.add({"project": p["name"]}, p["total"])
            running.add({"project": p["name"]}, p["running"])
    return [total, containers, running]


def _events_family(counts: Optional[Dict[str, int]]) -> MetricFamily:
    """Docker events of the last hour per action; every action is listed, also with 0."""
    family = MetricFamily(
        "container_events_last_hour",
        "Container events in the last hour by action (die, oom, restart, health_status, ...).",
    )
    if counts is not None:
        for action in EVENT_ACTIONS:
            family.add({"action": action}, counts.get(action, 0))
    return family


def render_metrics(
    containers: Optional[List[Dict[str, Any]]],
    now: Optional[float] = None,
    images: Optional[List[Dict[str, Any]]] = None,
    volumes: Optional[List[Dict[str, Any]]] = None,
    host_usage: Optional[Dict[str, Dict[str, Any]]] = None,
    projects: Optional[List[Dict[str, Any]]] = None,
    networks: Optional[List[Dict[str, Any]]] = None,
    events_last_hour: Optional[Dict[str, int]] = None,
) -> str:
    """
    Build the whole /metrics response. `containers` is None when the
    collector has not created the database yet; the other arguments are
    None (or empty) when that part has no data. `now` is for tests.
    """
    now = time.time() if now is None else now
    data = containers or []

    data_available = MetricFamily("data_available", "1 if the collector database has data.")
    data_available.add({}, containers is not None)

    # Standard Prometheus pattern: the build details are labels, the value is always 1
    build = config.get_build_info()
    build_info = MetricFamily("build_info", "Dashboard version and git commit (value is always 1).")
    build_info.add({"version": build["version"], "revision": build["revision"]}, 1)

    last_pass = MetricFamily(
        "last_pass_timestamp_seconds", "Unix time of the last successful collector pass."
    )
    data_age = MetricFamily("data_age_seconds", "Seconds since the last successful collector pass.")
    if data:
        last = max(_timestamp(c["last_seen_at"]) or 0 for c in data)
        last_pass.add({}, last)
        data_age.add({}, max(0.0, now - last))

    by_status = MetricFamily("containers", "Number of containers by status.")
    for status, count in sorted(Counter(c["status"] or "unknown" for c in data).items()):
        by_status.add({"status": status}, count)

    attention_total = MetricFamily(
        "containers_needing_attention", "Containers in the dashboard's 'Needs attention' block."
    )
    attention_total.add({}, sum(1 for c in data if attention_reasons(c)))

    families = {
        "info": MetricFamily("container_info", "Container metadata (value is always 1)."),
        "running": MetricFamily("container_running", "1 if the container is running."),
        "health": MetricFamily(
            "container_health_status",
            "Healthcheck state, one series per state (only containers with a healthcheck).",
        ),
        "attention": MetricFamily(
            "container_needs_attention",
            "1 if the container needs attention (unhealthy, crashed, OOM, restart loop).",
        ),
        "cpu": MetricFamily(
            "container_cpu_percent", "CPU usage in percent of one core (100 = one full core); point-in-time."
        ),
        "mem": MetricFamily("container_memory_usage_bytes", "Memory usage (raw memory_stats.usage)."),
        "mem_limit": MetricFamily("container_memory_limit_bytes", "Memory limit (host memory if unlimited)."),
        "disk_rw": MetricFamily("container_disk_rw_bytes", "Size of the container writable layer."),
        "disk_root": MetricFamily(
            "container_disk_root_fs_bytes", "Total container filesystem size including image layers."
        ),
        "net_rx": MetricFamily(
            "container_network_receive_bytes_total",
            "Bytes received on all interfaces since the container started.",
            "counter",
        ),
        "net_tx": MetricFamily(
            "container_network_transmit_bytes_total",
            "Bytes sent on all interfaces since the container started.",
            "counter",
        ),
        "block_read": MetricFamily(
            "container_block_read_bytes_total", "Bytes read from block devices since start.", "counter"
        ),
        "block_write": MetricFamily(
            "container_block_write_bytes_total", "Bytes written to block devices since start.", "counter"
        ),
        "pids": MetricFamily("container_pids", "Processes and threads in the container."),
        "pids_limit": MetricFamily("container_pids_limit", "PIDs limit (only containers with one)."),
        "restarts": MetricFamily(
            "container_restart_count", "Restarts by the restart policy (resets on manual start)."
        ),
        "exit_code": MetricFamily("container_exit_code", "Last exit code."),
        "oom": MetricFamily("container_oom_killed", "1 if the last stop was caused by the OOM killer."),
        "started": MetricFamily(
            "container_started_timestamp_seconds", "Unix time the container last started."
        ),
        "created": MetricFamily(
            "container_created_timestamp_seconds", "Unix time the container was created."
        ),
    }

    for c in data:
        ids: Labels = {"name": c["name"], "id": c["id"][:12]}
        families["info"].add(
            {
                **ids,
                "image": c.get("image") or "",
                "compose_project": c.get("compose_project") or "",
                "compose_service": c.get("compose_service") or "",
            },
            1,
        )
        families["running"].add(ids, c["status"] == "running")
        if c.get("health"):
            for state in HEALTH_STATES:
                families["health"].add({**ids, "health": state}, c["health"] == state)
        families["attention"].add(ids, bool(attention_reasons(c)))
        families["cpu"].add(ids, c.get("cpu_percent"))
        families["mem"].add(ids, c.get("mem_usage_bytes"))
        families["mem_limit"].add(ids, c.get("mem_limit_bytes"))
        families["disk_rw"].add(ids, c.get("size_rw_bytes"))
        families["disk_root"].add(ids, c.get("size_root_fs_bytes"))
        families["net_rx"].add(ids, c.get("net_rx_bytes"))
        families["net_tx"].add(ids, c.get("net_tx_bytes"))
        families["block_read"].add(ids, c.get("block_read_bytes"))
        families["block_write"].add(ids, c.get("block_write_bytes"))
        families["pids"].add(ids, c.get("pids"))
        families["pids_limit"].add(ids, c.get("pids_limit"))
        families["restarts"].add(ids, c.get("restart_count"))
        families["exit_code"].add(ids, c.get("exit_code"))
        families["oom"].add(ids, bool(c.get("oom_killed")))
        families["started"].add(ids, _timestamp(c.get("started_at")))
        families["created"].add(ids, _timestamp(c.get("created_at")))

    lines: List[str] = []
    inventory = _inventory_families(images, volumes, host_usage or {})
    for family in (
        build_info,
        data_available,
        last_pass,
        data_age,
        by_status,
        attention_total,
        *families.values(),
        *inventory,
        *_network_families(networks),
        *_compose_families(projects),
        _events_family(events_last_hour),
    ):
        lines.extend(family.render())
    return "\n".join(lines) + "\n"
