"""
Docker Compose projects ("stacks") for the dashboard.

Docker has no "stack" object: Compose is only a client. It stamps labels on
everything it creates, and the dashboard groups containers (and volumes)
by them:
- com.docker.compose.project                 project name
- com.docker.compose.service                 service name
- com.docker.compose.project.working_dir     project directory on the host
- com.docker.compose.project.config_files    compose file(s), comma separated
- com.docker.compose.oneoff                  "True" for `docker compose run` containers

The compose file itself is not read, so services that were never created
are unknown, and a project disappears after `docker compose down` (only its
named volumes may stay: such projects are shown as "down").

Pure functions, no database access.
"""

from __future__ import annotations

import shlex
from typing import Any, Dict, List, Optional

from app.routes.common import words_match
from app.state import attention_reasons

Container = Dict[str, Any]
Volume = Dict[str, Any]
Project = Dict[str, Any]

PROJECT_LABEL = "com.docker.compose.project"
WORKING_DIR_LABEL = "com.docker.compose.project.working_dir"
CONFIG_FILES_LABEL = "com.docker.compose.project.config_files"
ONEOFF_LABEL = "com.docker.compose.oneoff"
VERSION_LABEL = "com.docker.compose.version"

# running: all containers run; partial: some; stopped: none;
# down: no containers left, only volumes of the project
PROJECT_STATES = ("running", "partial", "stopped", "down")
PROJECT_FILTERS = ("all", *PROJECT_STATES)


def _project_state(running: int, total: int) -> str:
    if total == 0:
        return "down"
    if running == total:
        return "running"
    return "partial" if running else "stopped"


def _first_label(containers: List[Container], key: str) -> Optional[str]:
    """Labels are the same on all containers of a project; take the first non-empty one."""
    return next((c["labels"][key] for c in containers if c["labels"].get(key)), None)


def project_commands(project: Project) -> List[Dict[str, str]]:
    """
    Commands the user may copy and run on the host (the dashboard never runs
    them). `ps` and `logs` find the project by name; `up` and `down` need the
    compose file(s), so they are offered only when the path is known.
    """
    name = shlex.quote(project["name"])
    commands = [
        {"title": "Status", "command": f"docker compose -p {name} ps -a"},
        {"title": "Logs", "command": f"docker compose -p {name} logs -f --tail 100"},
    ]
    if project["config_files"]:
        files = " ".join(f"-f {shlex.quote(f)}" for f in project["config_files"])
        commands += [
            {"title": "Start / update", "command": f"docker compose -p {name} {files} up -d"},
            {"title": "Stop and remove containers", "command": f"docker compose -p {name} {files} down"},
        ]
    return commands


def _services(containers: List[Container]) -> List[Dict[str, Any]]:
    """Containers of one project grouped by service (several = replicas or `run` containers)."""
    by_service: Dict[str, List[Container]] = {}
    for c in containers:
        by_service.setdefault(c.get("compose_service") or "(no service)", []).append(c)
    services = []
    for name, members in sorted(by_service.items()):
        running = sum(1 for c in members if c["status"] == "running")
        services.append(
            {
                "name": name,
                "containers": members,
                "running": running,
                "total": len(members),
                "images": sorted({c.get("image") or "" for c in members} - {""}),
                "problems": sum(1 for c in members if attention_reasons(c)),
            }
        )
    return services


def group_projects(containers: List[Container], volumes: Optional[List[Volume]] = None) -> List[Project]:
    """
    One entry per Compose project (by name, "down" projects last), with containers, services,
    counts, state, networks, volumes, directory and compose files.
    """
    by_project: Dict[str, List[Container]] = {}
    for c in containers:
        if c.get("compose_project"):
            by_project.setdefault(c["compose_project"], []).append(c)

    volumes_by_project: Dict[str, List[str]] = {}
    for v in volumes or []:
        if v.get("compose_project"):
            volumes_by_project.setdefault(v["compose_project"], []).append(v["name"])

    projects = []
    for name in sorted(set(by_project) | set(volumes_by_project)):
        members = sorted(by_project.get(name, []), key=lambda c: c["name"])
        running = sum(1 for c in members if c["status"] == "running")
        mounted = {
            m["name"]
            for c in members
            for m in c.get("mounts", [])
            if m.get("type") == "volume" and m.get("name")
        }
        config_files = _first_label(members, CONFIG_FILES_LABEL)
        project = {
            "name": name,
            "containers": members,
            "services": _services(members),
            "running": running,
            "total": len(members),
            "state": _project_state(running, len(members)),
            "problems": sum(1 for c in members if attention_reasons(c)),
            "oneoff": sum(1 for c in members if c["labels"].get(ONEOFF_LABEL, "").lower() == "true"),
            "networks": sorted({n for c in members for n in c["networks"]}),
            "volumes": sorted(set(volumes_by_project.get(name, [])) | mounted),
            "working_dir": _first_label(members, WORKING_DIR_LABEL),
            "config_files": [f for f in (config_files or "").split(",") if f],
            "compose_version": _first_label(members, VERSION_LABEL),
        }
        project["commands"] = project_commands(project)
        projects.append(project)
    # Projects with containers first; "down" ones (only volumes left) at the end
    projects.sort(key=lambda p: (p["state"] == "down", p["name"]))
    return projects


def find_project(projects: List[Project], name: str) -> Optional[Project]:
    return next((p for p in projects if p["name"] == name), None)


def filter_projects(projects: List[Project], state: str) -> List[Project]:
    if state in PROJECT_STATES:
        return [p for p in projects if p["state"] == state]
    return projects


def project_counts(projects: List[Project]) -> Dict[str, int]:
    return {s: len(filter_projects(projects, s)) for s in PROJECT_FILTERS}


def matches_project(project: Project, query: str) -> bool:
    """Search in project, service, container, image, network and volume names and paths."""
    parts = [
        project["name"],
        project["working_dir"] or "",
        *project["config_files"],
        *project["networks"],
        *project["volumes"],
    ]
    for s in project["services"]:
        parts += [s["name"], *s["images"]]
    parts += [c["name"] for c in project["containers"]]
    return words_match("\n".join(parts), query)


def standalone_count(containers: List[Container]) -> int:
    """Containers not created by Compose."""
    return sum(1 for c in containers if not c.get("compose_project"))
