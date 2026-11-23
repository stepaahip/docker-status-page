"""
Prometheus metrics in the text exposition format, built from the latest
snapshot in SQLite. No client library is needed: the format is plain text.
https://prometheus.io/docs/instrumenting/exposition_formats/

Rules followed here:
- unknown values (e.g. CPU of a stopped container) are omitted, never 0;
- labels stay small (name, short id) to keep cardinality low; image and
  Compose data go to one `_info` metric;
- Docker labels are NOT exported (they may contain secrets).
"""

from __future__ import annotations

import time
from collections import Counter
from typing import Any, Dict, List, Optional, Tuple

from app.state import attention_reasons
from app.templating import parse_time

PREFIX = "docker_status_"
HEALTH_STATES = ("healthy", "unhealthy", "starting")

Labels = Dict[str, str]


def _escape(value: str) -> str:
    """Label values: escape backslash, double quote and newline."""
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def _format_value(value: float) -> str:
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
    moment = parse_time(value)
    return moment.timestamp() if moment else None


def render_metrics(containers: Optional[List[Dict[str, Any]]], now: Optional[float] = None) -> str:
    now = time.time() if now is None else now
    data = containers or []

    data_available = MetricFamily("data_available", "1 if the collector database has data.")
    data_available.add({}, containers is not None)

    last_pass = MetricFamily("last_pass_timestamp_seconds",
                             "Unix time of the last successful collector pass.")
    data_age = MetricFamily("data_age_seconds", "Seconds since the last successful collector pass.")
    if data:
        last = max(_timestamp(c["last_seen_at"]) or 0 for c in data)
        last_pass.add({}, last)
        data_age.add({}, max(0.0, now - last))

    by_status = MetricFamily("containers", "Number of containers by status.")
    for status, count in sorted(Counter(c["status"] or "unknown" for c in data).items()):
        by_status.add({"status": status}, count)

    attention_total = MetricFamily("containers_needing_attention",
                                   "Containers in the dashboard's 'Needs attention' block.")
    attention_total.add({}, sum(1 for c in data if attention_reasons(c)))

    families = {
        "info": MetricFamily("container_info", "Container metadata (value is always 1)."),
        "running": MetricFamily("container_running", "1 if the container is running."),
        "health": MetricFamily("container_health_status",
                               "Healthcheck state, one series per state (only containers with a healthcheck)."),
        "attention": MetricFamily("container_needs_attention",
                                  "1 if the container needs attention (unhealthy, crashed, OOM, restart loop)."),
        "cpu": MetricFamily("container_cpu_percent",
                            "CPU usage in percent of one core (100 = one full core); point-in-time."),
        "mem": MetricFamily("container_memory_usage_bytes", "Memory usage (raw memory_stats.usage)."),
        "mem_limit": MetricFamily("container_memory_limit_bytes", "Memory limit (host memory if unlimited)."),
        "disk_rw": MetricFamily("container_disk_rw_bytes", "Size of the container writable layer."),
        "disk_root": MetricFamily("container_disk_root_fs_bytes",
                                  "Total container filesystem size including image layers."),
        "restarts": MetricFamily("container_restart_count",
                                 "Restarts by the restart policy (resets on manual start)."),
        "exit_code": MetricFamily("container_exit_code", "Last exit code."),
        "oom": MetricFamily("container_oom_killed", "1 if the last stop was caused by the OOM killer."),
        "started": MetricFamily("container_started_timestamp_seconds", "Unix time the container last started."),
        "created": MetricFamily("container_created_timestamp_seconds", "Unix time the container was created."),
    }

    for c in data:
        ids: Labels = {"name": c["name"], "id": c["id"][:12]}
        families["info"].add({
            **ids,
            "image": c.get("image") or "",
            "compose_project": c.get("compose_project") or "",
            "compose_service": c.get("compose_service") or "",
        }, 1)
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
        families["restarts"].add(ids, c.get("restart_count"))
        families["exit_code"].add(ids, c.get("exit_code"))
        families["oom"].add(ids, bool(c.get("oom_killed")))
        families["started"].add(ids, _timestamp(c.get("started_at")))
        families["created"].add(ids, _timestamp(c.get("created_at")))

    lines: List[str] = []
    for family in (data_available, last_pass, data_age, by_status, attention_total, *families.values()):
        lines.extend(family.render())
    return "\n".join(lines) + "\n"
